"""
EPUB to audiobook with Kokoro TTS. Runs offline on Windows and macOS.
Part of readalong-studio. Use it in the terminal (below), or in the window app
(Transcript-generator-widget.py, tab "EPUB to audio"), which imports this file.

Step 1 - extract clean chapter text (check and edit the .txt files after this):
    python epub_to_audio.py extract "book.epub"
Step 2 - try voices on a short sample:
    python epub_to_audio.py sample "book_text" --voices bm_lewis af_heart
Step 3 - make the audiobook (one audio file + one .srt per chapter):
    python epub_to_audio.py speak "book_text"

Needs: kokoro-onnx and soundfile, plus kokoro-v1.0.onnx and voices-v1.0.bin
next to this script (or in a "models" folder next to it).
MP3 output needs ffmpeg on PATH (otherwise WAV is kept).
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Make printed text safe on Windows consoles (avoids UnicodeEncodeError)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


class UserError(Exception):
    """A problem the user can fix (missing file, bad option, ...)."""


def srt_time(seconds):
    """150.5 -> '00:02:30,500' (the time format used in .srt files)."""
    ms = int(round(max(0.0, seconds) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


# ---- Engine ------------------------------------------------------------------
# Everything below (up to "Command line") is also used by the readalong-studio window:
# Transcript-generator-widget.py imports this file. Keep this file in the same folder.
import bisect
import html
import posixpath
import zipfile
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

# ---- Audiobook settings (change these to set new defaults) ----
TTS_DIR = Path(__file__).resolve().parent
TTS_MODEL_NAME = "kokoro-v1.0.onnx"
TTS_VOICES_NAME = "voices-v1.0.bin"
DEFAULT_VOICE = "bm_lewis"      # try also: af_heart, am_michael, bm_george, bf_emma
DEFAULT_SPEED = 1.0             # 0.5 to 2.0. 0.9 is good for listen-and-repeat
NUMBERS_TO_WORDS = True         # 1984 -> nineteen eighty-four (keeps the .srt in sync)
TTS_WORDS_PER_SUBTITLE = 0      # 0 = whole sentence per subtitle, or e.g. 6 words
ALIGN_MODEL = "base"            # Whisper model for "exact timing" (optional)
SAMPLE_CHARS = 600              # length of the voice sample text
PAUSE_SENTENCE = 0.25           # seconds of silence after each sentence
PAUSE_PARAGRAPH = 0.6           # ... after each paragraph
PAUSE_HEADING = 1.0             # ... after the chapter title
MAX_CHUNK_CHARS = 350           # long sentences are split at , ; : before this
MIN_CHAPTER_WORDS = 80          # shorter sections (title page, etc.) are skipped
MP3_BITRATE = "64k"             # mono speech: 64k sounds clean and keeps files small
FIGURE_CAPTIONS = "read"        # "read", "announce" or "skip" for figure/table captions
PAUSE_CAPTION = 1.0             # seconds of silence before and after an announced caption
CAPTION_MODES = ("read", "announce", "skip")

ENGLISH_VOICES = [
    "af_heart", "af_bella", "af_nicole", "af_sarah", "af_sky", "af_nova", "af_river",
    "am_michael", "am_fenrir", "am_puck", "am_adam", "am_eric", "am_liam", "am_onyx",
    "bf_emma", "bf_isabella", "bf_alice", "bf_lily",
    "bm_george", "bm_lewis", "bm_daniel", "bm_fable",
]

# Do not open a black console window for ffmpeg on Windows
TTS_NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

SKIP_NAMES = re.compile(
    r"(cover|toc|contents|copyright|index|titlepage|halftitle|colophon|"
    r"acknowledg|also[-_ ]?by|nav)", re.I)
BLOCK_TAGS = {"p", "div", "li", "blockquote", "h1", "h2", "h3", "h4", "h5",
              "h6", "br", "tr", "section", "article", "pre"}
HEADING_TAGS = {"h1", "h2", "h3"}
DROP_TAGS = {"script", "style", "sup", "img", "svg", "figure", "figcaption",
             "table", "head", "title", "aside"}


# ---- Step 1: EPUB -> clean text ----------------------------------------------
class _TextExtractor(HTMLParser):
    """Collects paragraphs and the first heading from one XHTML file."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.paragraphs, self.buf = [], []
        self.title, self.in_heading, self.drop_depth = None, False, 0
        self._noteref = False

    def handle_starttag(self, tag, attrs):
        if tag in DROP_TAGS:
            self.drop_depth += 1
            return
        # epub footnote links: <a epub:type="noteref">
        if tag == "a" and any(v and "noteref" in v for _, v in attrs):
            self.drop_depth += 1
            self._noteref = True
            return
        if tag in BLOCK_TAGS:
            self._flush()
        if tag in HEADING_TAGS:
            self.in_heading = True

    def handle_endtag(self, tag):
        if tag in DROP_TAGS or (tag == "a" and self._noteref):
            self.drop_depth = max(0, self.drop_depth - 1)
            self._noteref = False
            return
        if tag in BLOCK_TAGS:
            text = self._flush()
            if tag in HEADING_TAGS and text and not self.title:
                self.title = text
            if tag in HEADING_TAGS:
                self.in_heading = False

    def handle_data(self, data):
        if self.drop_depth == 0:
            self.buf.append(data)

    def _flush(self):
        text = clean_text("".join(self.buf))
        self.buf = []
        if text:
            self.paragraphs.append(text)
        return text

    def close(self):
        super().close()
        self._flush()


def clean_text(text):
    text = html.unescape(text)
    text = re.sub(r"\[\d+\]|\(\d+\)(?=\s|$)", "", text)   # [12] footnote marks
    text = text.replace("\u00ad", "")                       # soft hyphens
    text = re.sub(r"\s+", " ", text).strip()
    return text


def read_epub(epub_path):
    """Returns a list of (file name, title, paragraphs) in reading order."""
    try:
        z = zipfile.ZipFile(epub_path)
    except (zipfile.BadZipFile, OSError):
        raise UserError(f"Cannot open {Path(epub_path).name}. Is it a real .epub file "
                        "without DRM?")
    with z:
        container = ET.fromstring(z.read("META-INF/container.xml"))
        opf_path = container.find(".//{*}rootfile").get("full-path")
        opf = ET.fromstring(z.read(opf_path))
        base = posixpath.dirname(opf_path)
        manifest = {i.get("id"): i for i in opf.iter() if i.tag.endswith("item")}
        spine = [r.get("idref") for r in opf.iter() if r.tag.endswith("itemref")]
        sections = []
        for idref in spine:
            item = manifest.get(idref)
            if item is None or "html" not in (item.get("media-type") or ""):
                continue
            if "nav" in (item.get("properties") or ""):
                continue
            href = posixpath.normpath(posixpath.join(base, item.get("href")))
            try:
                raw = z.read(href).decode("utf-8", errors="replace")
            except KeyError:
                continue
            parser = _TextExtractor()
            parser.feed(raw)
            parser.close()
            sections.append((posixpath.basename(href), parser.title, parser.paragraphs))
    return sections


def safe_name(text, limit=50):
    """A file name that is valid on Windows and macOS."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text or "").strip()
    text = re.sub(r"\s+", "_", text)[:limit].rstrip(". _")   # Windows: no trailing dot/space
    return text or "chapter"


def default_text_dir(epub):
    epub = Path(epub)
    return epub.with_name(epub.stem + "_text")


def extract_epub(epub, out_dir=None, overwrite=False):
    """EPUB -> one .txt per chapter (line 1 = title, then one paragraph per line)."""
    epub = Path(epub)
    if not epub.is_file():
        raise UserError(f"File not found: {epub}")
    out_dir = Path(out_dir) if out_dir else default_text_dir(epub)
    if any(out_dir.glob("*.txt")) and not overwrite:
        raise UserError(f"{out_dir} already has chapter files (maybe with your edits). "
                        "Use that folder, or delete it to extract again.")
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Reading {epub.name}", flush=True)
    kept, skipped = 0, []
    for name, title, paras in read_epub(epub):
        words = sum(len(p.split()) for p in paras)
        if SKIP_NAMES.search(name) or SKIP_NAMES.search(title or "") \
                or words < MIN_CHAPTER_WORDS:
            skipped.append(f"{name} ({words} words)")
            continue
        kept += 1
        title = title or f"Chapter {kept}"
        if paras and paras[0] == title:
            paras = paras[1:]
        path = out_dir / f"{kept:02d}_{safe_name(title)}.txt"
        path.write_text(title + "\n" + "\n".join(paras) + "\n", encoding="utf-8")
        print(f"  {path.name}  ({words} words)", flush=True)
    if not kept:
        raise UserError("No chapters found. The book may use an unusual layout.")
    print(f"\nSaved {kept} chapters to: {out_dir}")
    if skipped:
        print("Skipped (cover, contents, copyright, very short...):")
        for s in skipped:
            print(f"  - {s}")
    print("\nNext: open the .txt files and delete anything you don't want read aloud.",
          flush=True)
    return out_dir


# ---- Numbers -> words (so the .srt shows exactly what is spoken) -------------
_ONES = ("zero one two three four five six seven eight nine ten eleven twelve "
         "thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_SCALES = [(10**12, "trillion"), (10**9, "billion"), (10**6, "million"), (1000, "thousand")]
_ORDINAL = {"one": "first", "two": "second", "three": "third", "five": "fifth",
            "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}
_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def _two_digits(n):
    if n < 20:
        return _ONES[n]
    return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")


def _under_1000(n):
    if n < 100:
        return _two_digits(n)
    rest = n % 100
    return _ONES[n // 100] + " hundred" + (" and " + _two_digits(rest) if rest else "")


def say_number(n):
    """1234 -> 'one thousand two hundred and thirty-four'."""
    if n < 0:
        return "minus " + say_number(-n)
    if n < 1000:
        return _under_1000(n)
    parts = []
    for value, name in _SCALES:
        if n >= value:
            parts.append(say_number(n // value) + " " + name)
            n %= value
    if n:
        parts.append(("and " if n < 100 else "") + _under_1000(n))
    return " ".join(parts)


def say_digits(text):
    return " ".join(_ONES[int(c)] for c in text)


def say_ordinal(n):
    """21 -> 'twenty-first'."""
    head, last = re.match(r"(.*?)([a-z]+)$", say_number(n)).groups()
    if last in _ORDINAL:
        last = _ORDINAL[last]
    elif last.endswith("y"):
        last = last[:-1] + "ieth"
    else:
        last += "th"
    return head + last


def say_year(n):
    """1984 -> 'nineteen eighty-four', 1905 -> 'nineteen oh five', 2003 -> 'two thousand and three'."""
    if 2000 <= n <= 2009:
        return say_number(n)
    hi, lo = divmod(n, 100)
    if lo == 0:
        return _two_digits(hi) + " hundred"
    return _two_digits(hi) + " " + ("oh " + _ONES[lo] if lo < 10 else _two_digits(lo))


def _say_plain(int_part, dec_part=None):
    digits = int_part.replace(",", "")
    if len(digits) > 15 or (len(digits) > 1 and digits.startswith("0")):
        words = say_digits(digits)              # 007, very long numbers
    else:
        words = say_number(int(digits))
    if dec_part:
        words += " point " + say_digits(dec_part)
    return words


def _roman_to_int(s):
    total = 0
    for a, b in zip(s, s[1:] + " "):
        v = _ROMAN[a]
        total += -v if b != " " and _ROMAN[b] > v else v
    return total


def _money(m):
    symbol, whole, cents, scale = m.groups()
    unit = {"$": ("dollar", "cent"), "£": ("pound", "pence"), "€": ("euro", "cent")}[symbol]
    n = int(whole.replace(",", ""))
    if scale:                                   # $5 million -> five million dollars
        return f"{_say_plain(whole, cents)} {scale} {unit[0]}s"
    words = f"{say_number(n)} {unit[0]}{'' if n == 1 else 's'}"
    if cents and int(cents):
        c = int(cents.ljust(2, "0"))
        words += f" and {say_number(c)} {unit[1]}{'s' if unit[1] == 'cent' and c != 1 else ''}"
    return words


def _time(m):
    h, mins = int(m.group(1)), int(m.group(2))
    if mins == 0:
        return f"{say_number(h)} o'clock"
    return f"{say_number(h)} {'oh ' + _ONES[mins] if mins < 10 else _two_digits(mins)}"


def _year(m):
    words = say_year(int(m.group(1)))
    if m.group(2):                              # 1990s -> nineteen nineties
        words = words[:-1] + "ies" if words.endswith("y") else words + "s"
    return words


_NUM = r"\d{1,3}(?:,\d{3})+|\d+"
_NUMBER_RULES = [
    # Chapter IV -> Chapter four
    (re.compile(r"\b(Chapter|Part|Book|Volume|Act|Section)\s+([IVXLC]+)\b", re.I),
     lambda m: f"{m.group(1)} {say_number(_roman_to_int(m.group(2).upper()))}"),
    # $5, $1,200.50, £3.20, €10 million
    (re.compile(r"([$£€])\s?(" + _NUM + r")(?:\.(\d{1,2}))?(?:\s(million|billion|thousand))?\b"),
     _money),
    # 45%, 3.5 %
    (re.compile(r"(?<![\w.])(" + _NUM + r")(?:\.(\d+))?\s?%"),
     lambda m: _say_plain(m.group(1), m.group(2)) + " percent"),
    # 10:30 -> ten thirty
    (re.compile(r"(?<![\d:])\b([01]?\d|2[0-3]):([0-5]\d)\b(?!:\d)"), _time),
    # 1914-1918, pages 10–20 -> "to"
    (re.compile(r"(?<=\d)\s?[–-]\s?(?=\d)"), lambda m: " to "),
    # 1st, 22nd, 103rd
    (re.compile(r"(?<![\w.])(\d+)(?:st|nd|rd|th)\b", re.I),
     lambda m: say_ordinal(int(m.group(1)))),
    # years 1100-2099, also 1990s
    (re.compile(r"(?<![\w.,])(1[1-9]\d\d|20\d\d)(s?)\b(?![.,]\d)"), _year),
    # anything else: 10,000 / 2.5 / 42
    (re.compile(r"(?<![\w.,])(" + _NUM + r")(?:\.(\d+))?\b"),
     lambda m: _say_plain(m.group(1), m.group(2))),
    (re.compile(r"\s&\s"), lambda m: " and "),
]


def spoken_text(text):
    """Write numbers as words, the way Kokoro will say them (English only)."""
    for rx, fn in _NUMBER_RULES:
        text = rx.sub(fn, text)
    return text


# ---- Figure and table captions -----------------------------------------------
# A caption is a short line that starts with a label and a number, such as
# "Figure 1: Typical Twenty-Four-Hour Circadian Rhythm" or "Table 4". The picture is
# not in the text, so the caption can sound out of place. A sentence such as
# "Figure 2 shows how..." is not a caption: after the number there must be the end
# of the line or a : . - – — mark.
CAPTION_LINE = re.compile(
    r"^(?:figure|fig\.|table|chart|graph|diagram|illustration|plate|exhibit|map)"
    r"\s*(?:\d+|[IVXLC]+\b)(?:[.\-–]\d+)*[a-z]?"
    r"\s*(?:$|[:.\-–—]\s*\S)", re.I)
CAPTION_MAX_CHARS = 200        # longer lines are normal paragraphs


def is_caption(line):
    line = line.strip()
    return len(line) <= CAPTION_MAX_CHARS and bool(CAPTION_LINE.match(line))


def check_captions(captions):
    if captions not in CAPTION_MODES:
        raise UserError(f"Figure captions must be one of: {', '.join(CAPTION_MODES)}")


def count_captions(txt_path):
    lines = [l.strip() for l in
             Path(txt_path).read_text(encoding="utf-8-sig").splitlines() if l.strip()]
    return sum(is_caption(l) for l in lines[1:])


# ---- Text -> speech chunks --------------------------------------------------
ABBREVIATIONS = re.compile(
    r"\b(Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|No|Fig|Vol|Ch)\.$", re.I)


def split_sentences(paragraph):
    parts = re.split(r'(?<=[.!?…])["\'”’)\]]*\s+(?=[A-Z0-9"“‘\'(\[])', paragraph)
    merged = []
    for p in parts:                       # undo splits after "Mr." etc.
        if merged and ABBREVIATIONS.search(merged[-1]):
            merged[-1] += " " + p
        else:
            merged.append(p)
    chunks = []
    for s in (p.strip() for p in merged):
        while len(s) > MAX_CHUNK_CHARS:            # very long sentence
            cut = max(s.rfind(c, 0, MAX_CHUNK_CHARS) for c in ",;:—")
            cut = cut if cut > 40 else s.rfind(" ", 0, MAX_CHUNK_CHARS)
            chunks.append(s[:cut + 1].strip())
            s = s[cut + 1:].strip()
        if s:
            chunks.append(s)
    return chunks


def lang_for(voice):
    # a* = American, b* = British. Other languages: see Kokoro VOICES.md
    return {"a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr", "h": "hi",
            "i": "it", "j": "ja", "p": "pt-br", "z": "cmn"}.get(voice[:1], "en-us")


def chapter_plan(txt_path, numbers=True, lang="en-us", captions=FIGURE_CAPTIONS):
    """[(text, pause_after_seconds), ...] for one chapter file.
    captions: "read" (like any line), "announce" (longer pause around it) or "skip"."""
    check_captions(captions)
    lines = [l.strip() for l in
             Path(txt_path).read_text(encoding="utf-8-sig").splitlines() if l.strip()]
    if not lines:
        return []
    # Find captions before numbers become words ("Figure 1" -> "Figure one")
    caption = [False] + [is_caption(l) for l in lines[1:]]
    if numbers and lang.startswith("en"):
        lines = [spoken_text(l) for l in lines]
    plan = [(lines[0], PAUSE_HEADING)]
    for para, cap in zip(lines[1:], caption[1:]):
        if cap and captions == "skip":
            continue
        if cap and captions == "announce" and plan:
            text, pause = plan[-1]
            plan[-1] = (text, max(pause, PAUSE_CAPTION))      # pause before the caption
        sents = [s for s in split_sentences(para) if re.search(r"\w", s)]
        for i, s in enumerate(sents):
            last = i == len(sents) - 1
            if last and cap and captions == "announce":
                pause = PAUSE_CAPTION                          # pause after the caption
            else:
                pause = PAUSE_PARAGRAPH if last else PAUSE_SENTENCE
            plan.append((s, pause))
    return plan


# ---- Kokoro -----------------------------------------------------------------
_kokoro = {}


def _model_file(name):
    for folder in (TTS_DIR, TTS_DIR / "models", Path.cwd()):
        if (folder / name).is_file():
            return folder / name
    raise UserError(f"Missing {name}. Put kokoro-v1.0.onnx and voices-v1.0.bin next to "
                    f"{Path(__file__).name} (or in a 'models' folder). See the README.")


def load_kokoro():
    """Load Kokoro once and reuse it."""
    if "tts" not in _kokoro:
        try:
            from kokoro_onnx import Kokoro
        except ImportError:
            raise UserError("kokoro-onnx is not installed. Turn on your Python environment "
                            "and run: python -m pip install -U kokoro-onnx soundfile")
        model, voices = _model_file(TTS_MODEL_NAME), _model_file(TTS_VOICES_NAME)
        print("Loading the Kokoro voice model", flush=True)
        _kokoro["tts"] = Kokoro(str(model), str(voices))
    return _kokoro["tts"]


def check_voice(kokoro, voice):
    try:
        known = list(kokoro.get_voices())
    except Exception:          # older kokoro-onnx: skip the check
        return
    if voice not in known:
        raise UserError(f"Unknown voice '{voice}'. Available: {', '.join(sorted(known))}")


# ---- Subtitle timing ----------------------------------------------------------
def _word_weight(word):
    """Rough speaking time of a word: syllables count most, letters a little,
    and a comma or dash adds a short pause."""
    letters = re.sub(r"[^a-z]", "", word.lower())
    syllables = len(re.findall(r"[aeiouy]+", letters))
    if syllables > 1 and letters.endswith("e") and not letters.endswith(("le", "ee")):
        syllables -= 1                                   # silent e: "make", "time"
    weight = max(1, syllables) + len(letters) / 10
    weight += 1.5 * len(re.findall(r"\d", word))         # digits left in the text
    if word[-1:] in ",;:—–":
        weight += 0.8
    return weight


_align_models = {}


def whisper_words(audio_path, model_name, voice):
    """Exact word start times, by letting Whisper listen to the finished audio."""
    try:
        import whisper
    except ImportError:
        raise UserError("Exact timing needs Whisper: python -m pip install -U openai-whisper")
    if model_name not in _align_models:
        print(f"Loading Whisper model '{model_name}' for exact timing", flush=True)
        _align_models[model_name] = whisper.load_model(model_name)
    language = {"e": "es", "f": "fr", "h": "hi", "i": "it", "j": "ja",
                "p": "pt", "z": "zh"}.get(voice[:1], "en")
    print("    Checking word timing with Whisper", flush=True)
    result = _align_models[model_name].transcribe(
        str(audio_path), language=language, word_timestamps=True, fp16=False, verbose=None)
    return [w["start"] for s in result["segments"] for w in s.get("words", [])
            if w["word"].strip()]


def word_cues(spans, words_per_line=0, aligned=None):
    """spans: [(start, duration, text, pause_after), ...]
    One cue per word; the current word is inside <u>...</u>.
    With `aligned` (Whisper word starts), a sentence uses those exact times when
    Whisper heard the same number of words. Otherwise the time is shared by syllables."""
    cues = []
    for start, dur, text, pause in spans:
        words = text.split()
        if not words:
            continue
        end = start + dur
        starts = None
        if aligned:
            lo = bisect.bisect_left(aligned, start - 0.2)
            hi = bisect.bisect_left(aligned, end - 0.02)
            if hi - lo == len(words):
                starts = [min(max(t, start), end) for t in aligned[lo:hi]]
                starts[0] = start
        if starts is None:
            weights = [_word_weight(w) for w in words]
            total, t, starts = sum(weights), start, []
            for w in weights:
                starts.append(t)
                t += dur * w / total
        ends = starts[1:] + [end + pause]      # keep the line on screen during the pause
        n = words_per_line if words_per_line and words_per_line > 0 else len(words)
        for k in range(0, len(words), n):
            line = words[k:k + n]
            for j in range(len(line)):
                marked = " ".join(f"<u>{x}</u>" if m == j else x for m, x in enumerate(line))
                cues.append((starts[k + j], ends[k + j], marked))
    return cues


# ---- Speaking ---------------------------------------------------------------
def speak_chapter(kokoro, plan, voice, speed, wav_path, srt_path=None,
                  words_per_line=0, align_model=None):
    import numpy as np
    import soundfile as sf
    lang, rate, t, spans = lang_for(voice), 24000, 0.0, []
    total = len(plan)
    step = max(1, total // 10)
    with sf.SoundFile(str(wav_path), "w", samplerate=rate, channels=1) as wav:
        for n, (text, pause) in enumerate(plan, 1):
            samples, rate_out = kokoro.create(text, voice=voice, speed=speed, lang=lang)
            if rate_out != rate:
                raise UserError(f"Unexpected sample rate {rate_out}")
            wav.write(samples)
            dur = len(samples) / rate
            gap = int(pause / speed * rate)            # pauses follow the speed too
            wav.write(np.zeros(gap, dtype="float32"))
            spans.append((t, dur, text, gap / rate))
            t += dur + gap / rate
            if n % step == 0 or n == total:
                print(f"    {n}/{total} sentences ({n * 100 // total}%)", flush=True)
    if srt_path:
        aligned = whisper_words(wav_path, align_model, voice) if align_model else None
        cues = word_cues(spans, words_per_line, aligned)
        Path(srt_path).write_text("".join(
            f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{txt}\n\n"
            for i, (a, b, txt) in enumerate(cues, 1)), encoding="utf-8")
    return t


def to_mp3(wav_path):
    wav_path = Path(wav_path)
    if not shutil.which("ffmpeg"):
        print("    ffmpeg not found - keeping WAV", flush=True)
        return wav_path
    mp3 = wav_path.with_suffix(".mp3")
    tmp = wav_path.with_name(wav_path.stem + ".part.mp3")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path),
                    "-ac", "1", "-codec:a", "libmp3lame", "-b:a", MP3_BITRATE, str(tmp)],
                   check=True, creationflags=TTS_NO_WINDOW)
    try:
        os.replace(tmp, mp3)
    except PermissionError:
        raise UserError(f"Cannot replace {mp3.name}. Close it in your audio player and try again.")
    wav_path.unlink()
    return mp3


def chapter_files(folder, only=None):
    """All chapter .txt files in a folder, or only the ones that match
    (chapter numbers such as 5, or parts of a name such as Chapter_1)."""
    folder = Path(folder)
    if not folder.is_dir():
        raise UserError(f"Folder not found: {folder}")
    files = sorted(folder.glob("*.txt"))
    if not files:
        raise UserError(f"No .txt files found in: {folder}. Extract the EPUB first.")
    if only:
        keep = []
        for f in files:
            for key in only:
                key = str(key)
                if (key.isdigit() and f.stem.startswith(f"{int(key):02d}_")) or \
                        (not key.isdigit() and key.lower() in f.stem.lower()):
                    keep.append(f)
                    break
        if not keep:
            raise UserError(f"No chapter matches {only}. Files are: " +
                            ", ".join(f.name for f in files))
        files = keep
    return files


def check_speed(speed):
    if not 0.5 <= speed <= 2.0:
        raise UserError("Speed must be between 0.5 and 2.0")


def make_samples(txt_file, voices, speed=DEFAULT_SPEED, fmt="mp3", numbers=NUMBERS_TO_WORDS,
                 captions=FIGURE_CAPTIONS):
    """A short sample of one chapter in each voice. Returns the sample files."""
    check_speed(speed)
    check_captions(captions)
    kokoro = load_kokoro()
    txt_file = Path(txt_file)
    out_dir = txt_file.parent / "_samples"
    out_dir.mkdir(exist_ok=True)
    made = []
    for voice in voices:
        check_voice(kokoro, voice)
        plan, total = [], 0
        for text, pause in chapter_plan(txt_file, numbers, lang_for(voice), captions):
            plan.append((text, pause))
            total += len(text)
            if total >= SAMPLE_CHARS:
                break
        print(f"  {voice} (speed {speed})", flush=True)
        wav = out_dir / f"sample_{voice}_{speed}.wav"
        speak_chapter(kokoro, plan, voice, speed, wav)
        path = to_mp3(wav) if fmt == "mp3" else wav
        print(f"    -> {path}", flush=True)
        made.append(path)
    return made


def speak_chapters(files, voice=DEFAULT_VOICE, speed=DEFAULT_SPEED, fmt="mp3",
                   out_dir=None, overwrite=False, numbers=NUMBERS_TO_WORDS,
                   words_per_line=TTS_WORDS_PER_SUBTITLE, align_model=None,
                   captions=FIGURE_CAPTIONS):
    """Audio + word-highlighted .srt for each chapter file."""
    check_speed(speed)
    check_captions(captions)
    files = [Path(f) for f in files]
    kokoro = load_kokoro()
    check_voice(kokoro, voice)
    out_dir = Path(out_dir) if out_dir else files[0].parent / "_audio"
    out_dir.mkdir(parents=True, exist_ok=True)
    failed = []
    for i, txt in enumerate(files, 1):
        audio = out_dir / f"{txt.stem}.{fmt}"
        srt = out_dir / f"{txt.stem}.srt"
        if audio.exists() and srt.exists() and not overwrite:
            print(f"[{i}/{len(files)}] {txt.stem} - already done, skipping", flush=True)
            continue
        print(f"[{i}/{len(files)}] {txt.stem}", flush=True)
        wav = out_dir / f"{txt.stem}.wav"
        try:
            found = count_captions(txt)
            if found:
                how = {"read": "read as is", "announce": "announced with pauses",
                       "skip": "skipped"}[captions]
                print(f"    {found} figure/table caption(s): {how}", flush=True)
            plan = chapter_plan(txt, numbers, lang_for(voice), captions)
            secs = speak_chapter(kokoro, plan, voice, speed, wav, srt,
                                 words_per_line, align_model)
            if fmt == "mp3":
                to_mp3(wav)
            print(f"    {secs / 60:.1f} min", flush=True)
        except UserError:
            raise
        except Exception as e:     # one bad chapter does not stop the rest
            print(f"    FAILED: {type(e).__name__}: {e}", flush=True)
            failed.append(txt.stem)
    print(f"\nAudio and .srt files are in: {out_dir}", flush=True)
    if failed:
        raise UserError(f"{len(failed)} chapter(s) failed: {', '.join(failed)}. "
                        "Run again to retry them; finished chapters are skipped.")
    return out_dir


# ---- Command line -------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="EPUB to audiobook with Kokoro TTS")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_common(p):
        p.add_argument("--speed", type=float, default=DEFAULT_SPEED,
                       help="0.5 to 2.0 (default %(default)s)")
        p.add_argument("--format", choices=["mp3", "wav"], default="mp3")
        p.add_argument("--only", nargs="+",
                       help="chapter numbers or name parts, e.g. 5 7 or Chapter_1")
        p.add_argument("--no-numbers", dest="numbers", action="store_false",
                       default=NUMBERS_TO_WORDS, help="keep digits as they are")
        p.add_argument("--captions", choices=CAPTION_MODES, default=FIGURE_CAPTIONS,
                       help="figure/table captions: read as is, announce with pauses, "
                            "or skip (default %(default)s)")

    p = sub.add_parser("extract", help="EPUB -> one clean .txt per chapter")
    p.add_argument("epub")
    p.add_argument("--out", help="output folder (default: <book>_text)")
    p.add_argument("--overwrite", action="store_true",
                   help="extract again into a folder that already has chapters")

    p = sub.add_parser("sample", help="short sample in one or more voices")
    p.add_argument("folder", help="folder with the chapter .txt files")
    p.add_argument("--voices", nargs="+", default=[DEFAULT_VOICE])
    add_common(p)

    p = sub.add_parser("speak", help="make audio + .srt for every chapter")
    p.add_argument("folder", help="folder with the chapter .txt files")
    p.add_argument("--voice", default=DEFAULT_VOICE)
    p.add_argument("--out", help="output folder (default: <folder>/_audio)")
    p.add_argument("--overwrite", action="store_true",
                   help="redo chapters that already have audio")
    p.add_argument("--words-per-line", type=int, default=TTS_WORDS_PER_SUBTITLE,
                   help="words per subtitle line, 0 = whole sentence (default %(default)s)")
    p.add_argument("--align", nargs="?", const=ALIGN_MODEL, metavar="MODEL",
                   help=f"exact word timing with Whisper (default model: {ALIGN_MODEL})")
    add_common(p)

    args = ap.parse_args()
    try:
        if args.cmd == "extract":
            extract_epub(args.epub, args.out, args.overwrite)
        elif args.cmd == "sample":
            first = chapter_files(args.folder, args.only)[0]
            made = make_samples(first, args.voices, args.speed, args.format, args.numbers,
                                args.captions)
            print(f"\nListen to the samples in: {made[0].parent}")
        else:
            speak_chapters(chapter_files(args.folder, args.only), args.voice, args.speed,
                           args.format, args.out, args.overwrite, args.numbers,
                           args.words_per_line, args.align, args.captions)
            print("Done.")
    except UserError as e:
        sys.exit(f"ERROR: {e}")
    except KeyboardInterrupt:
        sys.exit("\nStopped.")


if __name__ == "__main__":
    main()
