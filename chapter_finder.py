"""
chapter_finder.py - find the chapters of an audiobook that has no chapter list inside
(for example a single .mp3), and save them as chapters.txt for Tab 4 (Split audiobook).

How it works:
  1. Pauses: ffmpeg lists every quiet part of the book (fast, no AI).
  2. Transcript: if the book has an .srt (Tab 1 "Transcript only", or the .srt files of
     its _parts), the narrator's chapter announcements are found in it, such as
     "Chapter Two", "Part 3" or "Prologue".
  3. Each announcement is moved back to the pause just before it, so no word is cut.
  No transcript, or no announcements in it? Then the longest pauses are used instead.

The result is a suggestion. Check it (Tab 4: Listen to start), fix chapters.txt if
needed, then split.

Used by Transcript-generator-widget.py (Tab 4). Also works on its own:
    python chapter_finder.py "My Book.mp3"
    python chapter_finder.py "My Book.mp3" --expected 24
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# ---- Settings ----
SILENCE_DB = -35            # quieter than this counts as a pause (dB). Noisy recording: try -30
MIN_SILENCE = 1.0           # shortest pause that is listed, in seconds
CHAPTER_SILENCE = 3.0       # pauses-only mode: a pause this long can be a chapter break
MIN_CHAPTER_MINUTES = 5     # pauses-only mode: chapters are at least this long
MIN_HEADING_GAP = 60        # transcript mode: two announcements closer than this (s): keep the first
SNAP_BEFORE = 10.0          # look this far back (s) from an announcement for the pause to cut in
LEAD_IN = 0.4               # each chapter starts this much (s) before the first word
OPENING_MIN = 20            # first chapter heard later than this (s): the part before it is "Opening"
HEADING_PAUSE = 1.0         # an announcement starts a sentence: a pause this long (s) or a . ? ! before it
TITLE_MAX_WORDS = 8         # words kept after "Chapter Two" as the chapter title
# "Chapter Two", "Part 3", "Book IV": these words, followed by a number
HEADING_WORDS = ("chapter", "part", "book")
# These words on their own, at the start of a sentence: "Prologue."
SECTION_WORDS = ("prologue", "epilogue", "introduction", "foreword", "preface", "afterword",
                 "conclusion", "acknowledgments", "acknowledgements", "appendix", "interlude",
                 "postscript")
PREVIEW_BEFORE = 5          # Listen to start: seconds before the chapter start
PREVIEW_LENGTH = 25         # ... and the length of the clip
PARTS_FOLDER_SUFFIX = "_parts"      # same as in Transcript-generator-widget.py
BACKUP_NAME = "chapters_old.txt"    # the previous chapters.txt is kept under this name

NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

NUMBER_WORDS = {
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
    "eighty", "ninety", "hundred", "first", "second", "third", "fourth", "fifth", "sixth",
    "seventh", "eighth", "ninth", "tenth", "eleventh", "twelfth", "thirteenth",
    "fourteenth", "fifteenth", "sixteenth", "seventeenth", "eighteenth", "nineteenth",
    "twentieth", "thirtieth", "fortieth", "fiftieth", "last", "final",
}
ROMAN = re.compile(r"^[ivxlc]+$")


class UserError(Exception):
    """A problem the user can fix."""


def log(message):
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def hms(seconds):
    """3725.5 -> '01:02:05.500' (the chapters.txt format)."""
    ms = int(round(max(0.0, seconds) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    return f"{h:02d}:{m:02d}:{ms / 1000:06.3f}"


def duration(media):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(media)],
                         capture_output=True, text=True, creationflags=NO_WINDOW)
    try:
        return float(out.stdout.strip())
    except ValueError:
        raise UserError(f"Cannot read the length of {Path(media).name}. Is it a real audio file?")


# =====================================================================
# 1. Pauses
# =====================================================================
def find_silences(media, total=None):
    """[(start, end), ...] of every pause of MIN_SILENCE seconds or more."""
    total = total or duration(media)
    log(f"Listening for pauses in {Path(media).name} (no AI, a few minutes for a long book)")
    proc = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-nostdin", "-i", str(media), "-vn", "-sn", "-dn",
         "-af", f"aresample=16000,silencedetect=noise={SILENCE_DB}dB:d={MIN_SILENCE}",
         "-f", "null", "-"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    silences, start, buf, next_report = [], None, b"", 10
    def read(line):
        nonlocal start, next_report
        m = re.search(r"silence_start: (-?[\d.]+)", line)
        if m:
            start = max(0.0, float(m.group(1)))
            return
        m = re.search(r"silence_end: ([\d.]+)", line)
        if m and start is not None:
            silences.append((start, float(m.group(1))))
            start = None
            return
        m = re.search(r"time=(\d+):(\d+):([\d.]+)", line)
        if m and total:
            done = (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))) / total
            if done * 100 >= next_report:
                log(f"  Pauses: {int(done * 100)}% checked")
                next_report = (int(done * 10) + 1) * 10
    while True:
        chunk = proc.stderr.read1(4096) if hasattr(proc.stderr, "read1") else proc.stderr.read(4096)
        if not chunk:
            break
        buf += chunk
        parts = re.split(rb"[\r\n]", buf)
        buf = parts.pop()
        for p in parts:
            read(p.decode("utf-8", "replace"))
    read(buf.decode("utf-8", "replace"))
    if proc.wait() != 0:
        raise UserError(f"ffmpeg could not read {Path(media).name}.")
    if start is not None:                      # quiet until the very end
        silences.append((start, total))
    log(f"  Found {len(silences)} pauses of {MIN_SILENCE:g} s or more")
    return silences


# =====================================================================
# 2. Transcript
# =====================================================================
_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
_MARK = re.compile(r"<u>.*?</u>|<font[^>]*>.*?</font>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")


def find_transcripts(media, folders=()):
    """[(srt file, offset in seconds), ...] for the book.
    <name>.srt (whole book), or the .srt files of its parts from Tab 1 (<name>_parts)."""
    media = Path(media)
    search = [Path(f) for f in folders if f] + [media.parent]
    for folder in search:
        for name in (media.stem + ".srt", media.stem + "_color.srt"):
            if (folder / name).is_file():
                return [(folder / name, 0.0)]
    pattern = re.compile(re.escape(media.stem) + r" - part (\d+) of (\d+)\.srt$")
    sets = {}                                  # number of parts -> {part number: file}
    for folder in [media.parent / (media.stem + PARTS_FOLDER_SUFFIX)] + search:
        if folder.is_dir():
            for f in folder.iterdir():
                m = pattern.match(f.name)
                if m:
                    sets.setdefault(int(m.group(2)), {}).setdefault(int(m.group(1)), f)
    if not sets:
        return []
    count, parts = max(sets.items(), key=lambda kv: len(kv[1]))
    missing = [i for i in range(1, count + 1) if i not in parts]
    if missing:
        log(f"  Parts without a transcript: {', '.join(map(str, missing))}. "
            "Chapters in them are not found. Transcribe them in Tab 1 first.")
    length = duration(media) / count           # Tab 1 cuts the parts with equal length
    return [(parts[i], (i - 1) * length) for i in sorted(parts)]


def srt_words(path, offset=0.0):
    """[(word, start), ...] from an .srt. Word-highlighted .srt: exact word times.
    Plain .srt: the time of each line is shared between its words."""
    raw = Path(path).read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
    cues = []
    for block in re.split(r"\n\s*\n", raw.strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = _TIME.search(line)
            if m:
                g = m.groups()
                s = int(g[0]) * 3600 + int(g[1]) * 60 + int(g[2]) + int(g[3]) / 10 ** len(g[3])
                e = int(g[4]) * 3600 + int(g[5]) * 60 + int(g[6]) + int(g[7]) / 10 ** len(g[7])
                body = " ".join(l.strip() for l in lines[i + 1:] if l.strip())
                if body:
                    cues.append((s, e, body))
                break
    words = []
    if any(_MARK.search(b) for _, _, b in cues):
        for s, _, body in cues:                # one cue per word: the marked word
            m = _MARK.search(body)
            if not m:
                continue
            plain = _TAG.sub("", body).split()
            idx = len(_TAG.sub("", body[:m.start()]).split())
            if idx < len(plain):
                words.append((plain[idx], s + offset))
    else:
        for s, e, body in cues:
            plain = _TAG.sub("", body).split()
            step = (e - s) / max(1, len(plain))
            words.extend((w, s + offset + k * step) for k, w in enumerate(plain))
    return words


def _norm(word):
    return re.sub(r"[^a-z0-9\-]", "", word.lower()).strip("-")


def _is_number(word):
    w = _norm(word)
    if not w:
        return False
    if w.isdigit() or ROMAN.match(w):
        return True
    return all(p in NUMBER_WORDS for p in w.split("-") if p)


def find_headings(words):
    """[(time, title), ...] for every chapter announcement in the transcript."""
    found = []
    n = len(words)
    def sentence_start(i):
        return (i == 0 or re.search(r"[.?!:;\"”]$", words[i - 1][0])
                or words[i][1] - words[i - 1][1] >= HEADING_PAUSE)
    def ends_here(j):
        return (j + 1 >= n or re.search(r"[.?!:]$", words[j][0])
                or words[j + 1][1] - words[j][1] >= HEADING_PAUSE)
    for i, (word, t) in enumerate(words):
        w = _norm(word)
        if not sentence_start(i):
            continue
        if w in HEADING_WORDS and i + 1 < n and _is_number(words[i + 1][0]):
            j = i + 1
            while j + 1 < n and _is_number(words[j + 1][0]) and not ends_here(j):
                j += 1                         # "twenty one"
        elif w in SECTION_WORDS and ends_here(i):
            j = i
        else:
            continue
        title = [x for x, _ in words[i:j + 1]]
        k = j + 1                              # the chapter name after "Chapter Two"
        while k < n and k - j <= TITLE_MAX_WORDS:
            title.append(words[k][0])
            if ends_here(k):
                break
            k += 1
        else:
            if k - j > TITLE_MAX_WORDS:        # no clear end: keep only "Chapter Two"
                title = [x for x, _ in words[i:j + 1]]
        text = " ".join(title).strip(" .,:;-–—")
        found.append((t, text[:1].upper() + text[1:]))
    return found


# =====================================================================
# 3. Put them together
# =====================================================================
def snap_to_pause(t, silences):
    """Move a start time back into the pause just before it."""
    best = None
    for s, e in silences:
        if t - SNAP_BEFORE <= e <= t + 0.3:
            best = (s, e)
        elif s > t + 0.3:
            break
    if best:
        return max(best[0], min(t, best[1]) - LEAD_IN), True
    return max(0.0, t - LEAD_IN), False


def pause_cuts(silences, total, expected=0):
    """Pauses only: [(start, title, found), ...] at the longest pauses."""
    gap = MIN_CHAPTER_MINUTES * 60
    pool = [(e - s, s, e) for s, e in silences if s > 1.0 and e < total - 1.0]
    if not expected:
        pool = [p for p in pool if p[0] >= CHAPTER_SILENCE]
    pool.sort(reverse=True)
    cuts = []
    for length, s, e in pool:
        if expected and len(cuts) >= expected - 1:
            break
        cut = max(s, e - LEAD_IN)
        if cut < gap or total - cut < gap or any(abs(cut - c) < gap for c, _ in cuts):
            continue
        cuts.append((cut, length))
    return [(c, None, f"pause {length:.1f} s") for c, length in sorted(cuts)]


def find_chapters(media, expected=0, folders=()):
    """Find the chapters. Returns (chapters, how). Each chapter:
    {"n", "title", "start", "end", "found"}  (found = how this start was found)."""
    media = Path(media)
    total = duration(media)
    silences = find_silences(media, total)
    cuts, how = [], "pauses"
    transcripts = find_transcripts(media, folders)
    if transcripts:
        words = []
        for srt, offset in transcripts:
            log(f"Reading the transcript: {srt.name}")
            words += srt_words(srt, offset)
        headings = find_headings(words)
        log(f"  Chapter announcements heard: {len(headings)}")
        for t, title in headings:
            start, snapped = snap_to_pause(t, silences)
            if cuts and start - cuts[-1][0] < MIN_HEADING_GAP:
                log(f"  Skipped '{title}' at {hms(t)}: too close to '{cuts[-1][1]}'")
                continue
            cuts.append((start, title, "transcript + pause" if snapped else "transcript"))
        if cuts:
            how = "transcript"
        else:
            log("  No chapter announcements in the transcript: using the pauses instead.")
    else:
        log("No transcript of this book: using the pauses only. For better results, "
            "make one first (Tab 1, Transcript only).")
    if not cuts:
        cuts = pause_cuts(silences, total, expected)
    if not cuts or cuts[0][0] > OPENING_MIN:   # the part before the first chapter
        cuts.insert(0, (0.0, "Opening" if how == "transcript" else None, "start of the book"))
    else:
        cuts[0] = (0.0,) + cuts[0][1:]
    chapters = []
    for k, (start, title, found) in enumerate(cuts):
        end = cuts[k + 1][0] if k + 1 < len(cuts) else total
        chapters.append({"n": k + 1, "title": title or f"Chapter {k + 1}",
                         "start": start, "end": end, "found": found})
    log(f"Found {len(chapters)} chapters ({how}).")
    if expected and len(chapters) != expected:
        log(f"  You expected {expected}. Check the list: add or remove lines in chapters.txt.")
    return chapters, how


# =====================================================================
# chapters.txt
# =====================================================================
def save_chapters(media, chapters, how, file_name="chapters.txt"):
    """Write chapters.txt next to the book. An existing one is kept as chapters_old.txt."""
    media = Path(media)
    path = media.parent / file_name
    if path.exists():
        first = path.read_text(encoding="utf-8-sig").partition("\n")[0]
        made_for = re.search(r"\(read from (.+)\)", first)
        if made_for and made_for.group(1) != media.name:
            raise UserError(f"The {file_name} in this folder belongs to {made_for.group(1)}. "
                            "Put each audiobook in its own folder.")
        os.replace(path, path.with_name(BACKUP_NAME))
        log(f"Kept the old list as {BACKUP_NAME}")
    lines = [f"# number, start, end   (read from {media.name})",
             f"# Found by Find chapters ({how}). Check the starts, fix them here if needed, "
             "then split. Text after # is the title [and how it was found]."]
    for c in chapters:
        title = c["title"].replace("#", "").replace("[", "(").replace("]", ")")
        lines.append(f"{c['n']}, {hms(c['start'])}, {hms(c['end'])}   # {title}   [{c['found']}]")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def titles_from_file(path):
    """{number: (title, found)} from the comments in chapters.txt."""
    titles = {}
    if not Path(path).is_file():
        return titles
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        m = re.match(r"\s*(\d+)\s*,[^#]*#\s*(.*?)\s*(?:\[([^\]]*)\])?\s*$", line)
        if m:
            titles[int(m.group(1))] = (m.group(2).strip(), (m.group(3) or "").strip())
    return titles


def make_preview(media, start, number):
    """A short clip around a chapter start, to check it by ear. Returns the clip path."""
    folder = Path(tempfile.gettempdir()) / "readalong-previews"
    folder.mkdir(exist_ok=True)
    clip = folder / f"chapter_{number:02d}_{int(time.time())}.mp3"
    begin = max(0.0, start - PREVIEW_BEFORE)
    out = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                          "-ss", f"{begin:.3f}", "-i", str(media), "-t", str(PREVIEW_LENGTH),
                          "-vn", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "64k", str(clip)],
                         capture_output=True, text=True, creationflags=NO_WINDOW)
    if out.returncode != 0:
        raise UserError(f"Could not make the clip: {out.stderr.strip()[-300:]}")
    log(f"Chapter {number}: playing from {hms(begin)} (the chapter starts after "
        f"{start - begin:.0f} s)")
    return clip


# =====================================================================
# Terminal
# =====================================================================
def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="Find the chapters of an audiobook without a "
                                            "chapter list and save them as chapters.txt.")
    p.add_argument("media", help="the audiobook, e.g. \"My Book.mp3\"")
    p.add_argument("--expected", type=int, default=0,
                   help="number of chapters you expect (pauses-only mode). 0 = find out")
    p.add_argument("--transcripts", default="",
                   help="another folder with the book's .srt (Tab 1 Save .txt/.srt to)")
    a = p.parse_args()
    media = Path(a.media.strip().strip("'\"")).expanduser()
    try:
        if not media.is_file():
            raise UserError(f"File not found: {media}")
        chapters, how = find_chapters(media, max(0, a.expected), [a.transcripts])
        saved = save_chapters(media, chapters, how)
    except UserError as e:
        raise SystemExit(f"ERROR: {e}")
    for c in chapters:
        print(f"  {c['n']:>3}  {hms(c['start'])}  {c['title']}   [{c['found']}]")
    log(f"Saved: {saved}")


if __name__ == "__main__":
    main()
