"""
readalong-studio

Run without options to open the window (GUI):
    python Transcript-generator-widget.py
Run the terminal version (Transcribe, Cut, Merge, Split):
    python Transcript-generator-widget.py --cli
    python Transcript-generator-widget.py --cli "C:\\path\\to\\file.mp4"

Tabs: Transcribe, Cut chapters, Merge files, Split audiobook (.m4b chapters -> .mp3 + .srt),
EPUB to audio (EPUB -> Kokoro speech + .srt; uses epub_to_audio.py from the same folder),
Notes to audio (Word/PDF/.txt/.md notes -> speech + .srt, optional merge and email summary;
uses notes_to_audio.py from the same folder)
"""
import bisect
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import warnings
from pathlib import Path

# The EPUB to audio tab uses epub_to_audio.py (same folder). Importing it is fast:
# Kokoro is loaded only when you make audio. If the file is missing, only that tab is off.
try:
    import epub_to_audio as e2a
    E2A_ERROR = None
except Exception as e:      # file missing or broken: the other tabs still work
    e2a, E2A_ERROR = None, f"{type(e).__name__}: {e}"

# The Notes to audio tab uses notes_to_audio.py (same folder), which uses epub_to_audio.py.
try:
    import notes_to_audio as n2a
    N2A_ERROR = None
except Exception as e:
    n2a, N2A_ERROR = None, f"{type(e).__name__}: {e}"

# Hide the harmless FP16 warning (we turn FP16 off ourselves below)
warnings.filterwarnings("ignore", message="FP16 is not supported on CPU")

# Make printed text safe on Windows consoles (avoids UnicodeEncodeError)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ---- Transcription settings ----
MODEL = "small"                # tiny, base, small, medium, large (bigger = slower, more accurate)
LANGUAGE = "en"
HIGHLIGHT_COLOR = "#F3F0FF"    # current word in the .srt files (sky blue)
WORDS_PER_SUBTITLE = 6         # words on each subtitle line in the .srt files
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".m4b", ".flac", ".ogg", ".aac"}
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS

# What the Transcribe job makes:
#   "text"  -> only transcript files (.txt and word-highlighted .srt), for audio and video. No video.
#   "video" -> audio: scrolling transcript video (.mp4); video: colored .srt subtitles
#   "srt"   -> audio + its existing .srt -> scrolling transcript video (.mp4). No Whisper.
#   "plain" -> audio -> .mp4 with a black screen and no text. No Whisper.
OUTPUT_MODE = "video"

# Where the Transcribe tab saves the .txt and .srt files.
# "" = next to each audio/video file. Or a folder, e.g. r"C:\Users\me\Documents\transcripts"
TRANSCRIPT_FOLDER = ""

# ---- Long files (too long to transcribe in one go) ----
PART_HOURS = 2                 # suggested length of each part, in hours
PARTS_FOLDER_SUFFIX = "_parts" # book.mp3 -> book_parts\


def default_font():
    """Pick a font file that exists on this operating system."""
    if sys.platform.startswith("win"):
        return str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf")
    if sys.platform == "darwin":
        return "/System/Library/Fonts/Supplemental/Arial.ttf"
    return "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


# ---- Video settings (audio -> transcript video) ----
VIDEO_WIDTH, VIDEO_HEIGHT = 1280, 720
VIDEO_FPS = 30
FONT_PATH = default_font()     # or set your own, e.g. r"C:\Windows\Fonts\segoeui.ttf"
FONT_SIZE = 48
LINE_HEIGHT = 72               # about 1.5 x FONT_SIZE
MAX_TEXT_WIDTH = int(VIDEO_WIDTH * 0.85)
WORDS_PER_LINE = 7             # maximum words on each line
READING_TOP = int(VIDEO_HEIGHT * 0.25)   # height of the first line on screen
SCROLL_TIME = 0.4              # seconds for the page to move up one line
SCROLL_STEPS = 8               # pictures used for each smooth scroll
SPOKEN_COLOR = (100, 92, 187)     # words already spoken: soft white
CURRENT_COLOR = (51, 170, 255)     # word being spoken: sky blue
UNSPOKEN_COLOR = (191, 172, 226)     # words not spoken yet: dim blue-gray

# ---- Chapter cutting ----
CHAPTER_FILE_NAME = "chapters.txt"

# ---- Split audiobook (.m4b / .m4a / .mp3 with chapters) ----
SPLIT_BITRATE = "64k"          # mono speech: clear and small
SPLIT_FOLDER_SUFFIX = "_chapters"   # book.m4b -> book_chapters\

# Force UTF-8 for the Whisper command, so it does not crash on special characters in Windows
UTF8_ENV = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}

# Do not open an extra black console window for ffmpeg/Whisper when the GUI is used
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


class UserError(Exception):
    """A problem the user can fix (wrong path, bad chapters.txt, ...)."""


# Problems the user can fix, from this file and from epub_to_audio.py
USER_ERRORS = (UserError, e2a.UserError) if e2a else (UserError,)


def log(message):
    """Print a message with the time, so you can see the script is working."""
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def check_ffmpeg():
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise UserError(
            "ffmpeg not found. macOS: brew install ffmpeg. "
            "Windows: winget install --id Gyan.FFmpeg -e, then reopen the terminal."
        )


def run_cmd(args, env=None):
    """Run ffmpeg or Whisper and show its output line by line.
    ffmpeg progress lines are shown at most every 2 seconds."""
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            env=env, creationflags=NO_WINDOW)
    buf, last_progress = b"", 0.0

    def show(raw):
        nonlocal last_progress
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            return
        if line.startswith(("frame=", "size=")):
            now = time.time()
            if now - last_progress < 2:
                return
            last_progress = now
        print("    " + line, flush=True)

    while True:
        chunk = proc.stdout.read1(4096)
        if not chunk:
            break
        buf += chunk
        parts = re.split(rb"[\r\n]", buf)
        buf = parts.pop()
        for p in parts:
            show(p)
    show(buf)
    if proc.wait() != 0:
        raise UserError(f"{Path(args[0]).name} stopped with an error (code {proc.returncode}). "
                        "See the lines above.")


def probe_streams(path):
    """Return the audio/video streams of a file, as reported by ffprobe."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels",
         "-of", "json", str(path)],
        capture_output=True, text=True, creationflags=NO_WINDOW,
    )
    if out.returncode != 0:
        raise UserError(f"Cannot read {Path(path).name}. Is it a real audio/video file?")
    return json.loads(out.stdout or "{}").get("streams", [])


def clean_path(raw):
    """Clean a path that was dragged or pasted into the terminal."""
    cleaned = raw.strip()
    if cleaned.startswith("& "):          # PowerShell drag-and-drop
        cleaned = cleaned[2:].strip()
    cleaned = cleaned.strip("'\"")
    if os.name != "nt":                   # macOS/Linux: "\ " means a space
        cleaned = cleaned.replace("\\ ", " ")
    if not cleaned:
        raise UserError("No path entered.")
    return Path(cleaned).expanduser()


def find_media(location):
    if not location.exists():
        raise UserError(f"Path not found: {location}")
    if location.is_dir():
        files = sorted(p for p in location.iterdir() if p.suffix.lower() in MEDIA_EXTENSIONS)
        if not files:
            raise UserError(f"No video or audio files found in {location}")
        return files
    if location.suffix.lower() not in MEDIA_EXTENSIONS:
        raise UserError(f"Unsupported file type: {location.suffix}")
    return [location]


def free_name(path):
    """Do not overwrite: talk_merged.mp3 -> talk_merged (2).mp3 if it exists."""
    if not path.exists():
        return path
    n = 2
    while True:
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def hex_color(rgb):
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def transcript_dir(media):
    """Folder for a file's .txt and .srt: TRANSCRIPT_FOLDER, or next to the file."""
    if TRANSCRIPT_FOLDER:
        folder = Path(TRANSCRIPT_FOLDER)
        folder.mkdir(parents=True, exist_ok=True)
        return folder
    return media.parent


def check_transcript_folder(raw):
    """Check a folder typed in the window. "" = next to each file. Returns the text to use."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    folder = clean_path(raw)
    if folder.exists() and not folder.is_dir():
        raise UserError(f"Save .txt/.srt to: {folder} is a file, not a folder.")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise UserError(f"Cannot create the folder {folder} ({e}).")
    return str(folder)


# =====================================================================
# Transcripts
# =====================================================================
_models = {}


def get_model():
    """Load the Whisper model once and reuse it for every file."""
    import whisper
    if MODEL not in _models:
        log(f"Loading Whisper model '{MODEL}' (the first time, it downloads the model)")
        _models[MODEL] = whisper.load_model(MODEL)
    return _models[MODEL]


def srt_time(seconds):
    """150.5 -> '00:02:30,500' (the time format used in .srt files)."""
    ms = int(round(max(0.0, seconds) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def highlighted_srt(segments):
    """Build a word-highlighted .srt, in the same style as Whisper's --highlight_words.
    Each subtitle line holds up to WORDS_PER_SUBTITLE words. For every word, one cue
    shows the whole line with that word inside <u>...</u>. Pauses between words get
    a cue without highlighting, so the line stays on screen.
    """
    blocks = []

    def add(start, end, text):
        if end > start:
            blocks.append((start, end, text))

    for seg in segments:
        words = [w for w in seg.get("words", []) if w["word"].strip()]
        for k in range(0, len(words), WORDS_PER_SUBTITLE):
            line = words[k:k + WORDS_PER_SUBTITLE]
            texts = [w["word"].strip() for w in line]
            plain = " ".join(texts)
            last = line[0]["start"]
            for i, w in enumerate(line):
                if w["start"] > last:
                    add(last, w["start"], plain)
                marked = " ".join(f"<u>{t}</u>" if j == i else t for j, t in enumerate(texts))
                add(w["start"], w["end"], marked)
                last = max(last, w["end"])
    return "\n".join(f"{n}\n{srt_time(s)} --> {srt_time(e)}\n{t}\n"
                     for n, (s, e, t) in enumerate(blocks, 1))


def make_text_transcript(media):
    """Any audio or video file: write <name>.txt and a word-highlighted <name>.srt. No video."""
    log(f"Making transcript (text only) for: {media.name}")
    model = get_model()
    log("Transcribing. This is the slowest step. Each sentence appears as it is done.")
    result = model.transcribe(str(media), language=LANGUAGE,
                              word_timestamps=True, fp16=False, verbose=True)
    segments = [s for s in result["segments"] if s["text"].strip()]
    if not segments:
        raise UserError(f"No words found in {media.name}.")
    out_dir = transcript_dir(media)
    # Plain text: one sentence (Whisper segment) per line, easy to read and edit
    txt_file = free_name(out_dir / (media.stem + ".txt"))
    txt_file.write_text("\n".join(s["text"].strip() for s in segments) + "\n", encoding="utf-8")
    # Subtitles with word-by-word <u>highlight</u> (for following along in a reader app)
    srt_file = free_name(out_dir / (media.stem + ".srt"))
    srt_file.write_text(highlighted_srt(segments), encoding="utf-8")
    log(f"Done: {txt_file}")
    log(f"Done: {srt_file}")


def make_subtitles(media):
    """Video files: create two .srt files (normal and colored)."""
    output_dir = transcript_dir(media)
    log(f"Making subtitles for: {media.name}")
    log("Transcribing. Whisper prints each sentence as it finishes.")
    run_cmd([
        sys.executable, "-m", "whisper", str(media),
        "--model", MODEL,
        "--language", LANGUAGE,
        "--fp16", "False",
        "--verbose", "True",
        "--word_timestamps", "True",
        "--highlight_words", "True",
        "--output_format", "srt",
        "--max_words_per_line", str(WORDS_PER_SUBTITLE),
        "--output_dir", str(output_dir),
    ], env=UTF8_ENV)
    log("Adding color to the subtitles")
    srt_file = output_dir / (media.stem + ".srt")
    text = srt_file.read_text(encoding="utf-8")
    text = text.replace("<u>", f'<font color="{HIGHLIGHT_COLOR}">').replace("</u>", "</font>")
    color_file = output_dir / (media.stem + "_color.srt")
    color_file.write_text(text, encoding="utf-8")
    log(f"Done: {srt_file}")
    log(f"Done: {color_file}")


def layout_words(words, font):
    """Place every word once. Lines are left-aligned, like a book page."""
    space = font.getlength(" ")
    lines, line, line_width = [], [], 0
    for i, w in enumerate(words):
        tw = font.getlength(w["word"])
        gap = space if line else 0
        too_wide = line and line_width + gap + tw > MAX_TEXT_WIDTH
        if too_wide or len(line) >= WORDS_PER_LINE:
            lines.append(line)
            line, line_width, gap = [], 0, 0
        line.append((i, tw))
        line_width += gap + tw
    if line:
        lines.append(line)
    left = (VIDEO_WIDTH - MAX_TEXT_WIDTH) // 2
    laid = []                       # laid[line] = [(word index, x), ...]
    word_line = [0] * len(words)    # which line each word is on
    for li, line in enumerate(lines):
        x = left
        placed = []
        for i, tw in line:
            placed.append((i, x))
            word_line[i] = li
            x += tw + space
        laid.append(placed)
    return laid, word_line


def draw_frame(words, laid, current, top, font, out_path):
    """Draw one picture. `top` is the line shown at the top of the reading area.
    It can be a decimal number while the page is scrolling."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (VIDEO_WIDTH, VIDEO_HEIGHT), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    for li in range(max(0, int(top) - 2), min(len(laid), int(top) + 6)):
        y = READING_TOP + (li - top) * LINE_HEIGHT
        for i, x in laid[li]:
            if i < current:
                color = SPOKEN_COLOR
            elif i == current:
                color = CURRENT_COLOR
            else:
                color = UNSPOKEN_COLOR
            draw.text((round(x), round(y)), words[i]["word"], font=font, fill=color)
    img.save(out_path)


# ---- Reading an existing .srt (video without transcribing) ----
_SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
_SRT_MARK = re.compile(r"<u>.*?</u>|<font[^>]*>.*?</font>", re.I | re.S)
_SRT_TAG = re.compile(r"<[^>]+>")


def read_srt_cues(path):
    """[(start, end, text), ...] from an .srt file."""
    raw = Path(path).read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
    cues = []
    for block in re.split(r"\n\s*\n", raw.strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = _SRT_TIME.search(line)
            if not m:
                continue
            g = m.groups()
            start = int(g[0]) * 3600 + int(g[1]) * 60 + int(g[2]) + float("0." + g[3])
            end = int(g[4]) * 3600 + int(g[5]) * 60 + int(g[6]) + float("0." + g[7])
            body = " ".join(l.strip() for l in lines[i + 1:] if l.strip())
            if body:
                cues.append((start, end, body))
            break
    return cues


def words_from_srt(path):
    """Word start times from an .srt, for the transcript video.
    Word-highlighted .srt files (Transcript only, Split audiobook, EPUB to audio, Whisper):
    each cue marks one word with <u>...</u> (or <font>), so its start time is exact.
    Plain .srt files: the time of each cue is shared evenly between its words.
    Returns (words, end of the last cue)."""
    cues = read_srt_cues(path)
    if not cues:
        raise UserError(f"No subtitles found in {Path(path).name}.")
    groups, cur = [], None       # one group = one subtitle line shown on screen
    for start, end, body in cues:
        plain = _SRT_TAG.sub("", body).split()
        if not plain:
            continue
        mark = _SRT_MARK.search(body)
        idx = len(_SRT_TAG.sub("", body[:mark.start()]).split()) if mark else None
        new = cur is None or cur["words"] != plain
        if not new and idx is not None and cur["exact"] and idx <= max(cur["exact"]):
            new = True           # the same line again (a repeated sentence)
        if new:
            cur = {"words": plain, "start": start, "end": end, "exact": {}}
            groups.append(cur)
        cur["end"] = max(cur["end"], end)
        if idx is not None and idx < len(plain):
            cur["exact"][idx] = start
    words, last = [], 0.0
    for g in groups:
        n = len(g["words"])
        known = dict(g["exact"])
        known.setdefault(0, g["start"])
        known[n] = max(g["end"], max(known.values()))
        points = sorted(known.items())
        for i, word in enumerate(g["words"]):
            if i in known:
                t = known[i]
            else:                # between two known words: share the time evenly
                (a, ta), (b, tb) = next((p, q) for p, q in zip(points, points[1:])
                                        if p[0] < i < q[0])
                t = ta + (tb - ta) * (i - a) / (b - a)
            t = max(t, last)     # keep the order
            words.append({"word": word, "start": t})
            last = t
    return words, max(g["end"] for g in groups)


def find_srt(media):
    """The .srt for a media file: <name>.srt or <name>_color.srt, in TRANSCRIPT_FOLDER
    (if set) or next to the file."""
    folders = [Path(TRANSCRIPT_FOLDER)] if TRANSCRIPT_FOLDER else []
    folders.append(media.parent)
    for folder in folders:
        for name in (media.stem + ".srt", media.stem + "_color.srt"):
            if (folder / name).is_file():
                return folder / name
    return None


def media_duration(path):
    """Length of a file in seconds (0 if ffprobe cannot tell)."""
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(path)],
                         capture_output=True, text=True, creationflags=NO_WINDOW)
    try:
        return float(out.stdout.strip())
    except ValueError:
        return 0.0


def make_video_from_srt(audio_path, srt_path):
    """Audio + its existing .srt -> transcript video. Whisper is not used."""
    log(f"Making transcript video for: {audio_path.name}")
    log(f"Using the existing subtitles: {srt_path} (no transcribing)")
    words, srt_end = words_from_srt(srt_path)
    total_duration = max(media_duration(audio_path), srt_end)
    log(f"Subtitles read: {len(words)} words, {total_duration:.1f} seconds of audio")
    render_transcript_video(audio_path, words, total_duration)


def make_plain_video(audio_path):
    """Audio -> <name>_video.mp4 with a black screen and no text. Whisper is not used.
    The picture never changes, so 1 frame per second is enough and it is fast."""
    out_video = free_name(audio_path.parent / (audio_path.stem + "_video.mp4"))
    log(f"Converting to MP4 (black screen, no text): {audio_path.name}")
    duration = media_duration(audio_path)
    if duration <= 0:
        raise UserError(f"Cannot read the length of {audio_path.name}. Is it a real audio file?")
    # MP3 and AAC sound can go into an MP4 as it is: no quality loss and much faster.
    # Other sound (WAV, FLAC, OGG, ...) is converted to AAC.
    codecs = [st.get("codec_name") for st in probe_streams(audio_path)
              if st.get("codec_type") == "audio"]
    if codecs and codecs[0] in ("mp3", "aac"):
        audio_args = ["-c:a", "copy"]
        log(f"Sound is {codecs[0].upper()}: copied as it is (fast, no quality loss).")
    else:
        audio_args = ["-c:a", "aac", "-b:a", "192k"]
        log("Sound is converted to AAC (slower).")
    # The exact length (-t) is used because -shortest can overshoot with an endless black input
    run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-stats",
        "-f", "lavfi", "-i", f"color=c=black:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:r=1",
        "-i", str(audio_path),
        "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p",
        *audio_args,
        "-t", f"{duration:.3f}", "-movflags", "+faststart",
        str(out_video),
    ])
    log(f"Done: {out_video}")


def make_transcript_video(audio_path):
    """Turn an audio file into an MP4 with a steady, scrolling transcript."""
    log(f"Making transcript video for: {audio_path.name}")
    model = get_model()
    log("Transcribing. This is the slowest step. Each sentence appears as it is done.")
    result = model.transcribe(str(audio_path), language=LANGUAGE,
                              word_timestamps=True, fp16=False, verbose=True)
    words = []
    for segment in result["segments"]:
        for w in segment.get("words", []):
            text = w["word"].strip()
            if text:
                words.append({"word": text, "start": w["start"]})
    if not words:
        raise UserError("No words found in the audio.")
    total_duration = result["segments"][-1]["end"]
    log(f"Transcription finished: {len(words)} words, {total_duration:.1f} seconds of audio")
    render_transcript_video(audio_path, words, total_duration)


def render_transcript_video(audio_path, words, total_duration):
    """Draw the scrolling transcript and join it with the audio into <name>_transcript.mp4.
    words: [{"word", "start"}, ...] in order."""
    from PIL import ImageFont
    out_video = free_name(audio_path.parent / (audio_path.stem + "_transcript.mp4"))
    try:
        font = ImageFont.truetype(FONT_PATH, FONT_SIZE)
    except OSError:
        raise UserError(f"Font not found: {FONT_PATH}. Change FONT_PATH in the script.")
    laid, word_line = layout_words(words, font)
    log(f"Layout ready: {len(laid)} lines of text")
    starts = [w["start"] for w in words]

    def target_top(i):
        return 0 if i < 0 else max(0, word_line[i] - 1)

    scrolls = []    # (start time, top before, top after)
    for i in range(len(words)):
        before, after = target_top(i - 1), target_top(i)
        if after != before:
            scrolls.append((starts[i], before, after))
    log(f"Page scrolls {len(scrolls)} times")

    def top_at(t):
        top = 0.0
        for t0, a, b in scrolls:
            if t < t0:
                break
            if t >= t0 + SCROLL_TIME:
                top = b
            else:
                p = (t - t0) / SCROLL_TIME
                return a + (b - a) * p * p * (3 - 2 * p)   # slow start, slow end
        return top

    moments = {0.0}
    moments.update(starts)
    for t0, _, _ in scrolls:
        for s in range(1, SCROLL_STEPS):
            moments.add(t0 + SCROLL_TIME * s / SCROLL_STEPS)
    moments = sorted(m for m in moments if m < total_duration)
    log(f"Drawing {len(moments)} pictures for the video")
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        entries = []
        report_every = max(1, len(moments) // 10)
        for n, t in enumerate(moments):
            t_next = moments[n + 1] if n + 1 < len(moments) else total_duration
            duration = t_next - t
            if duration <= 0:
                continue
            current = bisect.bisect_right(starts, t) - 1
            path = tmp / f"frame_{n:06d}.png"
            draw_frame(words, laid, current, top_at(t), font, path)
            entries.append((path, duration))
            if (n + 1) % report_every == 0 or n + 1 == len(moments):
                log(f"Pictures drawn: {n + 1} of {len(moments)} ({(n + 1) * 100 // len(moments)}%)")
        if not entries:
            raise UserError("Could not build any frames.")
        list_file = tmp / "frames.txt"
        lines = []
        for img, dur in entries:
            lines.append(f"file '{img.as_posix()}'")
            lines.append(f"duration {dur:.3f}")
        lines.append(f"file '{entries[-1][0].as_posix()}'")  # ffmpeg needs the last picture again
        list_file.write_text("\n".join(lines), encoding="utf-8")
        log("Building the video with ffmpeg")
        run_cmd([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-stats",
            "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-i", str(audio_path),
            "-map", "0:v", "-map", "1:a",
            "-vf", f"fps={VIDEO_FPS}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest",
            str(out_video),
        ])
    log(f"Done: {out_video}")


def transcribe_all(files, mode=None):
    """mode "text": only .txt + .srt.  mode "video": transcript video / colored subtitles.
    mode "srt": transcript video from the existing .srt next to each audio file (no Whisper).
    mode "plain": audio -> .mp4 with a black screen, no text (no Whisper)."""
    mode = mode or OUTPUT_MODE
    if mode == "plain":
        made = 0
        for media in files:
            if media.suffix.lower() not in AUDIO_EXTENSIONS:
                log(f"Skipped {media.name}: it is already a video.")
                continue
            make_plain_video(media)
            made += 1
        if not made:
            raise UserError("No audio files found. This option converts audio files only.")
        return
    if mode == "srt":
        made = 0
        for media in files:
            if media.suffix.lower() not in AUDIO_EXTENSIONS:
                log(f"Skipped {media.name}: it is already a video.")
                continue
            srt = find_srt(media)
            if srt is None:
                msg = (f"No subtitles for {media.name}. Put {media.stem}.srt next to it "
                       "(or in the Save .txt/.srt to folder), "
                       "or make one first with 'Transcript only'.")
                if len(files) == 1:
                    raise UserError(msg)
                log(f"Skipped: {msg}")
                continue
            make_video_from_srt(media, srt)
            made += 1
        if not made:
            raise UserError("No audio file with a matching .srt was found.")
        return
    for media in files:
        if mode == "text":
            make_text_transcript(media)
        elif media.suffix.lower() in AUDIO_EXTENSIONS:
            make_transcript_video(media)
        else:
            make_subtitles(media)


# =====================================================================
# Long files: cut into equal parts when there is not enough memory
# =====================================================================
def is_memory_error(e):
    """Whisper/numpy MemoryError, or PyTorch's 'not enough memory' RuntimeError."""
    return isinstance(e, MemoryError) or (
        isinstance(e, RuntimeError) and "not enough memory" in str(e).lower())


def hours_minutes(seconds):
    """49923 -> '13 h 52 min'."""
    m = int(round(seconds / 60))
    h, m = divmod(m, 60)
    return f"{h} h {m} min" if h else f"{m} min"


def suggested_parts(seconds):
    """Number of parts of about PART_HOURS each (at least 2)."""
    return max(2, -(-int(seconds) // int(PART_HOURS * 3600)))


def split_into_parts(media, parts):
    """Cut a file into equal parts, without re-encoding (fast, no quality loss).
    book.mp3 -> book_parts/book - part 1 of 2.mp3, ... Parts that already exist are kept."""
    total = media_duration(media)
    if total <= 0:
        raise UserError(f"Cannot read the length of {media.name}.")
    out_dir = media.parent / (media.stem + PARTS_FOLDER_SUFFIX)
    out_dir.mkdir(exist_ok=True)
    is_video = media.suffix.lower() in VIDEO_EXTENSIONS
    ext = ".m4a" if media.suffix.lower() == ".m4b" else media.suffix.lower()
    length = total / parts
    made = []
    for i in range(parts):
        part = out_dir / f"{media.stem} - part {i + 1} of {parts}{ext}"
        made.append(part)
        if part.exists():
            log(f"  Part {i + 1} of {parts} already exists")
            continue
        start = i * length
        log(f"  Cutting part {i + 1} of {parts} ({fmt_time(start)} to {fmt_time(start + length)})")
        keep = ["-map", "0", "-c", "copy"] if is_video else ["-vn", "-c:a", "copy"]
        run_cmd(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                 "-ss", f"{start:.3f}", "-i", str(media), "-t", f"{length:.3f}",
                 "-map_chapters", "-1", *keep, str(part)])
    log(f"Parts saved in: {out_dir}")
    return made


def ask_parts_console(name, seconds, suggested):
    """Terminal version of the question (the window shows a pop-up instead)."""
    answer = input(f"{name} ({hours_minutes(seconds)}) is too long to transcribe in one go. "
                   f"Cut it into how many parts? Enter = {suggested}, 0 = stop: ").strip()
    if not answer:
        return suggested
    return int(answer) if answer.isdigit() and int(answer) >= 2 else None


def transcribe_or_split(files, mode=None, ask=None):
    """Like transcribe_all, but if a file is too long for the memory, ask how many
    equal parts to cut it into, then transcribe each part."""
    mode = mode or OUTPUT_MODE
    if mode not in ("text", "video"):          # no Whisper: nothing to split
        return transcribe_all(files, mode)
    ask = ask or ask_parts_console
    for media in files:
        try:
            transcribe_all([media], mode)
        except Exception as e:
            if not is_memory_error(e):
                raise
            seconds = media_duration(media)
            log(f"Not enough memory for {media.name} ({hours_minutes(seconds)} long)")
            parts = ask(media.name, seconds, suggested_parts(seconds))
            if not parts:
                raise UserError(f"{media.name} is too long to transcribe in one go. "
                                "Run it again and choose a number of parts, or cut it "
                                "yourself in Tab 2 or Tab 4.")
            log(f"Cutting {media.name} into {parts} parts of about "
                f"{hours_minutes(seconds / parts)}")
            transcribe_or_split(split_into_parts(media, parts), mode, ask)


# =====================================================================
# Chapter cutting
# =====================================================================
def parse_time(text, line_no=None):
    """Turn '1:02:30', '1:02:30.250', '02:30' or '150' into seconds."""
    where = f" (line {line_no})" if line_no else ""
    parts = text.strip().split(":")
    if len(parts) > 3:
        raise UserError(f"Bad time '{text}'{where}. Use a dot before milliseconds: 01:01:20.000")
    try:
        seconds = 0.0
        for part in parts:
            seconds = seconds * 60 + float(part)
    except ValueError:
        raise UserError(f"Bad time '{text}'{where}. Use hh:mm:ss, mm:ss or seconds.")
    return seconds


def parse_chapters(text):
    """Read chapter lines: number, start, end. Lines starting with # are ignored."""
    chapters = {}
    for line_no, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.lstrip("\\").split("#")[0].strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 3:
            raise UserError(f"Line {line_no} needs exactly 3 parts (number, start, end): {raw_line!r}")
        try:
            number = int(parts[0])
        except ValueError:
            raise UserError(f"Line {line_no}: chapter number must be a whole number: {parts[0]!r}")
        start, end = parse_time(parts[1], line_no), parse_time(parts[2], line_no)
        if end <= start:
            raise UserError(f"Line {line_no}: end time must be after start time.")
        chapters[number] = (start, end)
    if not chapters:
        raise UserError("No chapters found.")
    return chapters


def load_chapters(folder):
    path = folder / CHAPTER_FILE_NAME
    if not path.exists():
        raise UserError(f"Create {path} first. It must be next to your media file.")
    return parse_chapters(path.read_text(encoding="utf-8-sig"))


def parse_order(text):
    try:
        wanted = [int(x) for x in text.replace(" ", "").split(",") if x]
    except ValueError:
        raise UserError("Chapter order must be numbers separated by commas, e.g. 4,14,7")
    if not wanted:
        raise UserError("Enter the chapters to keep, e.g. 4,14,7")
    return wanted


def cut_chapters(media, wanted, chapters=None):
    """Cut the chosen chapters out of one file and join them in the order given."""
    if chapters is None:
        chapters = load_chapters(media.parent)
    missing = [n for n in wanted if n not in chapters]
    if missing:
        raise UserError(f"These chapters are not in the list: {missing}")
    is_audio = media.suffix.lower() in AUDIO_EXTENSIONS
    ext = ".mp3" if is_audio else ".mp4"
    name = "_".join(str(n) for n in wanted)
    out_file = free_name(media.parent / f"{media.stem}_chapters_{name}{ext}")
    log(f"Cutting chapters {wanted} from {media.name}")
    if is_audio:
        encode = ["-vn", "-c:a", "libmp3lame", "-q:a", "2"]
    else:
        encode = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"]
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        part_files = []
        for k, n in enumerate(wanted):
            start, end = chapters[n]
            part = tmp / f"part_{k:03d}{ext}"
            log(f"  Chapter {n}: {start:.3f}s to {end:.3f}s")
            run_cmd([
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-stats",
                "-ss", f"{start:.3f}", "-i", str(media),
                "-t", f"{end - start:.3f}", *encode, str(part),
            ])
            part_files.append(part)
        list_file = tmp / "parts.txt"
        list_file.write_text("\n".join(f"file '{p.as_posix()}'" for p in part_files),
                             encoding="utf-8")
        log("  Joining the chapters")
        run_cmd([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-c", "copy", str(out_file),
        ])
    log(f"Done: {out_file}")
    return out_file


# =====================================================================
# Merging files
# =====================================================================
def merge_files(files, out_file=None):
    """Join several files into one, in the order given.
    Same format (e.g. parts of one recording): fast join, no quality loss.
    Different formats: everything is converted to match the first file."""
    if len(files) < 2:
        raise UserError("Add at least 2 files to merge.")
    for f in files:
        if not f.exists():
            raise UserError(f"File not found: {f}")
    kinds = {f.suffix.lower() in AUDIO_EXTENSIONS for f in files}
    if len(kinds) > 1:
        raise UserError("Do not mix audio and video files. Merge only audio or only video.")
    is_audio = kinds.pop()
    infos = [probe_streams(f) for f in files]

    def signature(streams):
        keep = ("audio",) if is_audio else ("video", "audio")
        return [tuple(s.get(k) for k in ("codec_type", "codec_name", "width", "height",
                                          "r_frame_rate", "sample_rate", "channels"))
                for s in streams if s.get("codec_type") in keep]

    same = all(signature(i) == signature(infos[0]) for i in infos) and signature(infos[0])
    first = files[0]
    if out_file is None:
        ext = first.suffix.lower() if same else (".mp3" if is_audio else ".mp4")
        out_file = first.parent / f"{first.stem}_merged{ext}"
    out_file = free_name(out_file)
    log(f"Merging {len(files)} files:")
    for n, f in enumerate(files, 1):
        log(f"  {n}. {f.name}")
    if same:
        log("All files have the same format: fast join (no re-encoding).")
        with tempfile.TemporaryDirectory() as tmp_dir:
            list_file = Path(tmp_dir) / "merge.txt"
            list_file.write_text(
                "\n".join("file '{}'".format(f.resolve().as_posix().replace("'", r"'\''"))
                          for f in files), encoding="utf-8")
            maps = ["-map", "0:a"] if is_audio else ["-map", "0:v", "-map", "0:a?"]
            run_cmd(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-stats",
                     "-f", "concat", "-safe", "0", "-i", str(list_file),
                     *maps, "-c", "copy", str(out_file)])
        log(f"Done: {out_file}")
        return out_file
    log("Files have different formats: converting while joining (slower).")
    inputs = []
    for f in files:
        inputs += ["-i", str(f)]
    chains, labels = [], ""
    if is_audio:
        for i in range(len(files)):
            chains.append(f"[{i}:a:0]aresample=44100,aformat=channel_layouts=stereo[a{i}]")
            labels += f"[a{i}]"
        graph = ";".join(chains) + f";{labels}concat=n={len(files)}:v=0:a=1[a]"
        out_args = ["-map", "[a]", "-c:a", "libmp3lame", "-q:a", "2"]
    else:
        for f, streams in zip(files, infos):
            if not any(s.get("codec_type") == "audio" for s in streams):
                raise UserError(f"{f.name} has no sound. All videos need sound to be merged.")
        v0 = next((s for s in infos[0] if s.get("codec_type") == "video"), None)
        if v0 is None:
            raise UserError(f"{first.name} has no picture.")
        w, h = v0["width"] - v0["width"] % 2, v0["height"] - v0["height"] % 2
        for i in range(len(files)):
            chains.append(
                f"[{i}:v:0]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={VIDEO_FPS},format=yuv420p[v{i}]")
            chains.append(f"[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo[a{i}]")
            labels += f"[v{i}][a{i}]"
        graph = ";".join(chains) + f";{labels}concat=n={len(files)}:v=1:a=1[v][a]"
        out_args = ["-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-c:a", "aac"]
    run_cmd(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-stats",
             *inputs, "-filter_complex", graph, *out_args, str(out_file)])
    log(f"Done: {out_file}")
    return out_file


# =====================================================================
# Split audiobook: chapters from the file's own metadata -> .mp3 + .srt
# =====================================================================
def safe_name(text, limit=50):
    """A file name that is valid on Windows and macOS."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text or "").strip()
    text = re.sub(r"\s+", "_", text)[:limit].rstrip(". _")   # Windows: no trailing dot/space
    return text or "chapter"


def fmt_time(seconds):
    """3725.5 -> '1:02:05'."""
    seconds = int(round(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def read_chapters(media):
    """Chapter list from the file itself (ffprobe), or from chapters.txt next to it.
    Returns (chapters, source). Each chapter: {"n", "title", "start", "end"}."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_chapters", "-show_entries", "format=duration",
         "-of", "json", str(media)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=NO_WINDOW)
    if out.returncode != 0:
        raise UserError(f"Cannot read {media.name}. Is it a real audio file without DRM?")
    data = json.loads(out.stdout or "{}")
    total = float(data.get("format", {}).get("duration") or 0)
    chapters = []
    for i, c in enumerate(data.get("chapters", []), 1):
        start, end = float(c["start_time"]), float(c["end_time"])
        if end - start < 0.5:                  # empty marker
            continue
        title = (c.get("tags", {}) or {}).get("title", "").strip() or f"Chapter {i}"
        chapters.append({"n": len(chapters) + 1, "title": title, "start": start, "end": end})
    if chapters:
        if total and chapters[-1]["end"] > total:
            chapters[-1]["end"] = total
        return chapters, "file"
    txt = media.parent / CHAPTER_FILE_NAME
    if txt.exists():
        first = txt.read_text(encoding="utf-8-sig").partition("\n")[0]
        made_for = re.search(r"\(read from (.+)\)", first)
        if made_for and made_for.group(1) != media.name:
            raise UserError(f"{media.name} has no chapter list inside, and the "
                            f"{CHAPTER_FILE_NAME} in this folder belongs to "
                            f"{made_for.group(1)}. Put the book in its own folder.")
        parsed = parse_chapters(txt.read_text(encoding="utf-8-sig"))
        return [{"n": n, "title": f"Chapter {n}", "start": a, "end": b}
                for n, (a, b) in sorted(parsed.items())], "chapters.txt"
    raise UserError(f"{media.name} has no chapter list inside. Create {CHAPTER_FILE_NAME} "
                    "next to it (number, start, end) and try again.")


def save_chapter_list(media, chapters):
    """Write the file's chapters as chapters.txt, so the Cut chapters tab can use them.
    An existing chapters.txt is never overwritten."""
    path = media.parent / CHAPTER_FILE_NAME
    if path.exists():
        return None
    lines = ["# number, start, end   (read from " + media.name + ")"]
    for c in chapters:
        lines.append(f"{c['n']}, {c['start']:.3f}, {c['end']:.3f}   # {c['title']}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def chapter_file_stem(c):
    return f"{c['n']:02d}_{safe_name(c['title'])}"


def split_folder(media):
    return media.with_name(media.stem + SPLIT_FOLDER_SUFFIX)


def write_transcript(audio, txt_file, srt_file):
    """Whisper one chapter -> .txt (one sentence per line) + word-highlighted .srt."""
    model = get_model()
    result = model.transcribe(str(audio), language=LANGUAGE,
                              word_timestamps=True, fp16=False, verbose=False)
    segments = [s for s in result["segments"] if s["text"].strip()]
    if not segments:
        log(f"    No words found in {audio.name}. Skipping the .srt.")
        return
    txt_file.write_text("\n".join(s["text"].strip() for s in segments) + "\n",
                        encoding="utf-8")
    srt_file.write_text(highlighted_srt(segments), encoding="utf-8")


def split_audiobook(media, chapters, transcribe=True, overwrite=False, total=None):
    """Cut every chosen chapter to its own .mp3 and (optionally) Whisper it to .srt + .txt.
    Finished chapters are skipped, so a stopped job can be continued."""
    total = total or max(c["n"] for c in chapters)
    out_dir = split_folder(media)
    out_dir.mkdir(exist_ok=True)
    log(f"Splitting {media.name} into {len(chapters)} chapter(s)")
    log(f"Output folder: {out_dir}")
    failed = []
    for k, c in enumerate(chapters, 1):
        stem = chapter_file_stem(c)
        mp3, srt, txt = (out_dir / f"{stem}{ext}" for ext in (".mp3", ".srt", ".txt"))
        log(f"[{k}/{len(chapters)}] {stem}  ({fmt_time(c['end'] - c['start'])})")
        try:
            if mp3.exists() and not overwrite:
                log("    Audio already done")
            else:
                part = out_dir / f"{stem}.part.mp3"
                run_cmd(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                         "-ss", f"{c['start']:.3f}", "-i", str(media),
                         "-t", f"{c['end'] - c['start']:.3f}",
                         "-map", "0:a:0", "-vn", "-map_metadata", "-1", "-map_chapters", "-1",
                         "-ac", "1", "-c:a", "libmp3lame", "-b:a", SPLIT_BITRATE,
                         "-metadata", f"title={c['title']}",
                         "-metadata", f"album={media.stem}",
                         "-metadata", f"track={c['n']}/{total}",
                         str(part)])
                try:
                    os.replace(part, mp3)
                except PermissionError:
                    raise UserError(f"Cannot replace {mp3.name}. Close it in your player "
                                    "and try again.")
            if transcribe:
                if srt.exists() and not overwrite:
                    log("    Transcript already done")
                else:
                    log("    Transcribing with Whisper")
                    write_transcript(mp3, txt, srt)
            log("    Done")
        except UserError:
            raise
        except Exception as e:      # one bad chapter does not stop the rest
            log(f"    FAILED: {type(e).__name__}: {e}")
            failed.append(stem)
    if failed:
        raise UserError(f"{len(failed)} chapter(s) failed: {', '.join(failed)}. "
                        "Run again to retry them; finished chapters are skipped.")
    log(f"Done: {out_dir}")
    return out_dir


def open_in_system(path):
    """Open a folder with Explorer / Finder."""
    if os.name == "nt":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


# =====================================================================
# Terminal version (--cli)
# =====================================================================
def run_cli(args):
    check_ffmpeg()
    raw = " ".join(args) if args else input("Drag a video/audio file or folder here, then press Enter: ")
    files = find_media(clean_path(raw))
    log(f"Found {len(files)} file(s) to process")
    choice = input("Press Enter to transcribe with video, 't' for transcript text only, "
                   "'v' for video from the existing .srt (no transcribing), "
                   "'p' for plain MP4 (black screen, no text), "
                   "'s' to split an audiobook into chapters (.mp3 + .srt), "
                   "'m' to merge, or chapters to keep (e.g. 4,14,7): ").strip()
    if choice.lower() == "s":
        for media in files:
            chapters, source = read_chapters(media)
            log(f"{media.name}: {len(chapters)} chapters (from {source})")
            if source == "file":
                saved = save_chapter_list(media, chapters)
                if saved:
                    log(f"Saved the chapter list to {saved}")
            split_audiobook(media, chapters)
    elif choice.lower() == "m":
        merge_files(files)
    elif choice.lower() == "t":
        transcribe_or_split(files, "text")
    elif choice.lower() == "v":
        transcribe_all(files, "srt")
    elif choice.lower() == "p":
        transcribe_all(files, "plain")
    elif choice:
        wanted = parse_order(choice)
        for media in files:
            cut_chapters(media, wanted)
    else:
        transcribe_or_split(files, "video")
    log("All files finished.")


# =====================================================================
# Window version (default)
# =====================================================================
class QueueWriter:
    """Send printed text to the window instead of the terminal."""

    def __init__(self, q):
        self.q = q

    def write(self, text):
        if text:
            self.q.put(text)

    def flush(self):
        pass


def run_gui():
    import tkinter as tk
    from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk

    root = tk.Tk()
    root.title("readalong-studio")
    root.geometry("940x880")
    root.minsize(780, 760)

    messages = queue.Queue()
    sys.stdout = sys.stderr = QueueWriter(messages)
    busy = {"on": False}
    action_buttons = []
    media_types = [("Audio and video", " ".join(f"*{e}" for e in sorted(MEDIA_EXTENSIONS))),
                   ("All files", "*.*")]

    # ---------- shared helpers ----------
    def start_job(job, *args, needs_ffmpeg=True):
        if busy["on"]:
            messagebox.showinfo("Busy", "Please wait until the current job finishes.")
            return
        busy["on"] = True
        for b in action_buttons:
            b.config(state="disabled")
        status.set("Working... see the log below.")

        def worker():
            try:
                if needs_ffmpeg:
                    check_ffmpeg()
                job(*args)
                log("All finished.")
                root.after(0, finish, None)
            except USER_ERRORS as e:
                log(f"ERROR: {e}")
                root.after(0, finish, str(e))
            except Exception as e:  # unexpected problem: show it, keep the window open
                log(f"ERROR: {type(e).__name__}: {e}")
                root.after(0, finish, f"{type(e).__name__}: {e}")

        threading.Thread(target=worker, daemon=True).start()

    def finish(error):
        busy["on"] = False
        for b in action_buttons:
            b.config(state="normal")
        if error:
            status.set("Stopped with an error.")
            messagebox.showerror("Problem", error)
        else:
            status.set("Finished. The log shows where the new files are.")

    def pump_log():
        try:
            while True:
                log_box.configure(state="normal")
                log_box.insert("end", messages.get_nowait())
                log_box.see("end")
                log_box.configure(state="disabled")
        except queue.Empty:
            pass
        root.after(100, pump_log)

    # "File too long" pop-up. Jobs run in another thread, so they ask the window
    # (main thread) through this queue and wait for the answer.
    part_requests = queue.Queue()

    def answer_part_requests():
        while not part_requests.empty():
            name, seconds, suggested, reply, done = part_requests.get()
            try:
                reply["n"] = simpledialog.askinteger(
                    "File too long",
                    f"{name} is {hours_minutes(seconds)} long. That is too long to "
                    f"transcribe in one go on this computer (not enough memory).\n\n"
                    f"Cut it into how many equal parts?\n"
                    f"2 = two halves, 3 = three thirds, and so on.\n"
                    f"Suggested: {suggested} (about {hours_minutes(seconds / suggested)} each).\n\n"
                    f"The parts go into a {PARTS_FOLDER_SUFFIX} folder next to the file, "
                    f"then each part is transcribed.\nCancel = stop.",
                    initialvalue=suggested, minvalue=2, maxvalue=100, parent=root)
            finally:
                done.set()
        root.after(300, answer_part_requests)

    def ask_parts(name, seconds, suggested):
        reply, done = {}, threading.Event()
        part_requests.put((name, seconds, suggested, reply, done))
        done.wait()
        return reply.get("n")

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=False, padx=8, pady=(8, 4))

    # ---------- Tab 1: Transcribe ----------
    tab_t = ttk.Frame(notebook, padding=10)
    notebook.add(tab_t, text="Transcribe")
    t_path = tk.StringVar()
    # Files picked with File... (one or several). The box then shows a short summary;
    # if you type or paste a path into the box instead, that path is used.
    t_picked = {"files": [], "label": None}

    def t_pick_files():
        picked = filedialog.askopenfilenames(filetypes=media_types)
        if not picked:
            return
        files = [Path(f) for f in picked]
        if len(files) == 1:
            t_picked["files"], t_picked["label"] = [], None
            t_path.set(str(files[0]))
            return
        names = ", ".join(f.name for f in files[:3]) + (", ..." if len(files) > 3 else "")
        label = f"{len(files)} files: {names}"
        t_picked["files"], t_picked["label"] = files, label
        t_path.set(label)

    def t_pick_folder():
        folder = filedialog.askdirectory()
        if folder:
            t_picked["files"], t_picked["label"] = [], None
            t_path.set(folder)

    def t_files():
        """The files to transcribe: the files picked with File..., or the typed path."""
        if t_picked["files"] and t_path.get() == t_picked["label"]:
            missing = [f for f in t_picked["files"] if not f.is_file()]
            if missing:
                raise UserError(f"File not found: {missing[0]}")
            return list(t_picked["files"])
        return find_media(clean_path(t_path.get()))

    ttk.Label(tab_t, text="File(s) or folder:").grid(row=0, column=0, sticky="w")
    ttk.Entry(tab_t, textvariable=t_path).grid(row=0, column=1, columnspan=3, sticky="ew", padx=4)
    ttk.Button(tab_t, text="File(s)...", command=t_pick_files).grid(row=0, column=4)
    ttk.Button(tab_t, text="Folder...", command=t_pick_folder).grid(row=0, column=5, padx=(4, 0))

    # Where the .txt and .srt files go. Empty = next to each file (TRANSCRIPT_FOLDER default).
    out_var = tk.StringVar(value=TRANSCRIPT_FOLDER)
    ttk.Label(tab_t, text="Save .txt/.srt to:").grid(row=1, column=0, sticky="w", pady=(6, 0))
    t_out_entry = ttk.Entry(tab_t, textvariable=out_var)
    t_out_entry.grid(row=1, column=1, columnspan=3, sticky="ew", padx=4, pady=(6, 0))
    t_out_browse = ttk.Button(tab_t, text="Browse...", command=lambda: out_var.set(
        filedialog.askdirectory() or out_var.get()))
    t_out_browse.grid(row=1, column=4, pady=(6, 0))
    t_out_clear = ttk.Button(tab_t, text="Clear", command=lambda: out_var.set(""))
    t_out_clear.grid(row=1, column=5, padx=(4, 0), pady=(6, 0))
    ttk.Label(tab_t, foreground="gray",
              text="Empty = next to each file. Videos (.mp4) are always saved next to the file."
              ).grid(row=2, column=1, columnspan=5, sticky="w", padx=4)

    mode_var = tk.StringVar(value=OUTPUT_MODE)
    model_var = tk.StringVar(value=MODEL)
    lang_var = tk.StringVar(value=LANGUAGE)
    size_var = tk.IntVar(value=FONT_SIZE)
    wpl_var = tk.IntVar(value=WORDS_PER_LINE)
    scroll_var = tk.DoubleVar(value=SCROLL_TIME)

    mode_box = ttk.Frame(tab_t)
    mode_box.grid(row=3, column=0, columnspan=6, sticky="w", pady=(10, 0))
    mode_row = ttk.Frame(mode_box)
    mode_row.pack(anchor="w")
    ttk.Label(mode_row, text="Make:").pack(side="left", padx=(0, 8))
    ttk.Radiobutton(mode_row, text="Transcript only (.txt + .srt)", value="text",
                    variable=mode_var).pack(side="left", padx=(0, 16))
    ttk.Radiobutton(mode_row, text="Transcript video / colored subtitles", value="video",
                    variable=mode_var).pack(side="left", padx=(0, 16))
    mode_row2 = ttk.Frame(mode_box)
    mode_row2.pack(anchor="w", pady=(2, 0))
    ttk.Label(mode_row2, text="", width=6).pack(side="left", padx=(0, 8))   # lines up under "Make:"
    ttk.Radiobutton(mode_row2, text="Video from existing .srt", value="srt",
                    variable=mode_var).pack(side="left", padx=(0, 16))
    ttk.Radiobutton(mode_row2, text="Plain MP4 (black screen, no text)", value="plain",
                    variable=mode_var).pack(side="left")

    ttk.Label(tab_t, text="Model:").grid(row=4, column=0, sticky="w", pady=(10, 0))
    t_model_box = ttk.Combobox(tab_t, textvariable=model_var, width=10, state="readonly",
                               values=["tiny", "base", "small", "medium", "large"])
    t_model_box.grid(row=4, column=1, sticky="w", padx=4, pady=(10, 0))
    ttk.Label(tab_t, text="Language:").grid(row=4, column=2, sticky="e", pady=(10, 0))
    t_lang_entry = ttk.Entry(tab_t, textvariable=lang_var, width=6)
    t_lang_entry.grid(row=4, column=3, sticky="w", padx=4, pady=(10, 0))

    # Look settings: only used for the transcript video
    style_widgets = []
    ttk.Label(tab_t, text="Font size:").grid(row=5, column=0, sticky="w", pady=4)
    w = ttk.Spinbox(tab_t, from_=24, to=96, textvariable=size_var, width=6)
    w.grid(row=5, column=1, sticky="w", padx=4)
    style_widgets.append(w)
    ttk.Label(tab_t, text="Words per line:").grid(row=5, column=2, sticky="e")
    w = ttk.Spinbox(tab_t, from_=3, to=15, textvariable=wpl_var, width=6)
    w.grid(row=5, column=3, sticky="w", padx=4)
    style_widgets.append(w)
    ttk.Label(tab_t, text="Scroll time (s):").grid(row=6, column=0, sticky="w")
    w = ttk.Spinbox(tab_t, from_=0.1, to=2.0, increment=0.1, textvariable=scroll_var, width=6)
    w.grid(row=6, column=1, sticky="w", padx=4)
    style_widgets.append(w)

    colors = {"Current word": list(CURRENT_COLOR), "Spoken words": list(SPOKEN_COLOR),
              "Not spoken yet": list(UNSPOKEN_COLOR)}
    color_row = ttk.Frame(tab_t)
    color_row.grid(row=7, column=0, columnspan=6, sticky="w", pady=(10, 0))

    def make_color_button(label):
        swatch = tk.Label(color_row, width=3, bg=hex_color(colors[label]), relief="solid", bd=1)

        def pick():
            rgb, _ = colorchooser.askcolor(color=hex_color(colors[label]), title=label)
            if rgb:
                colors[label] = [int(c) for c in rgb]
                swatch.config(bg=hex_color(colors[label]))

        btn = ttk.Button(color_row, text=label, command=pick)
        btn.pack(side="left", padx=(0, 4))
        swatch.pack(side="left", padx=(0, 16))
        style_widgets.append(btn)

    for label in colors:
        make_color_button(label)

    hint = tk.StringVar()
    ttk.Label(tab_t, textvariable=hint, foreground="gray").grid(
        row=8, column=0, columnspan=6, sticky="w", pady=(10, 0))

    def on_mode_change(*_):
        mode = mode_var.get()
        no_style = mode in ("text", "plain")
        no_whisper = mode in ("srt", "plain")
        for widget in style_widgets:
            widget.state(["disabled"] if no_style else ["!disabled"])
        t_model_box.state(["disabled"] if no_whisper else ["!disabled", "readonly"])
        t_lang_entry.state(["disabled"] if no_whisper else ["!disabled"])
        for widget in (t_out_entry, t_out_browse, t_out_clear):   # Plain MP4 makes no .txt/.srt
            widget.state(["disabled"] if mode == "plain" else ["!disabled"])
        if mode == "text":
            hint.set("Audio or video → <name>.txt (plain text) and <name>.srt (word-by-word <u>highlight</u>). "
                     "No video is made, so it is much faster.")
        elif mode == "srt":
            hint.set("Audio + <name>.srt (next to it, or in Save .txt/.srt to) → <name>_transcript.mp4. "
                     "No transcribing.")
        elif mode == "plain":
            hint.set("Audio → <name>_video.mp4 with a black screen and no text. "
                     "No transcribing. Fast. Video files are skipped.")
        else:
            hint.set("Video → colored .srt subtitles.  Audio → scrolling transcript video (.mp4). "
                     "Always transcribes again.")

    mode_var.trace_add("write", on_mode_change)
    on_mode_change()

    def on_transcribe():
        global MODEL, LANGUAGE, FONT_SIZE, LINE_HEIGHT, WORDS_PER_LINE, SCROLL_TIME
        global CURRENT_COLOR, SPOKEN_COLOR, UNSPOKEN_COLOR, HIGHLIGHT_COLOR, TRANSCRIPT_FOLDER
        try:
            files = t_files()
            out_folder = check_transcript_folder(out_var.get())
            size = int(size_var.get())
            wpl = int(wpl_var.get())
            scroll = float(scroll_var.get())
        except UserError as e:
            messagebox.showerror("Problem", str(e))
            return
        except (tk.TclError, ValueError):
            messagebox.showerror("Problem", "Font size, words per line and scroll time must be numbers.")
            return
        TRANSCRIPT_FOLDER = out_folder
        MODEL, LANGUAGE = model_var.get(), lang_var.get().strip() or "en"
        FONT_SIZE, LINE_HEIGHT = max(12, size), int(max(12, size) * 1.5)
        WORDS_PER_LINE, SCROLL_TIME = max(1, wpl), max(0.05, scroll)
        CURRENT_COLOR = tuple(colors["Current word"])
        SPOKEN_COLOR = tuple(colors["Spoken words"])
        UNSPOKEN_COLOR = tuple(colors["Not spoken yet"])
        HIGHLIGHT_COLOR = hex_color(CURRENT_COLOR)
        log(f"{len(files)} file(s) to process. .txt/.srt go to: "
            f"{out_folder or 'next to each file'}")
        start_job(transcribe_or_split, files, mode_var.get(), ask_parts)

    b = ttk.Button(tab_t, text="Start", command=on_transcribe)
    b.grid(row=9, column=0, columnspan=6, sticky="w", pady=(12, 0))
    action_buttons.append(b)
    tab_t.columnconfigure(1, weight=1)

    # ---------- Tab 2: Cut chapters ----------
    tab_c = ttk.Frame(notebook, padding=10)
    notebook.add(tab_c, text="Cut chapters")
    c_path = tk.StringVar()
    order_var = tk.StringVar()
    template = "# number, start, end   (dot before milliseconds: 01:01:20.250)\n1, 00:00:00, 00:10:00\n"

    def load_chapter_text():
        p = clean_path(c_path.get()) if c_path.get().strip() else None
        chapter_box.delete("1.0", "end")
        if p and (p.parent / CHAPTER_FILE_NAME).exists():
            chapter_box.insert("1.0", (p.parent / CHAPTER_FILE_NAME).read_text(encoding="utf-8-sig"))
            chapter_info.set(f"Loaded {p.parent / CHAPTER_FILE_NAME}")
        else:
            chapter_box.insert("1.0", template)
            chapter_info.set("No chapters.txt next to this file yet. Edit the list; it is saved when you cut.")

    def pick_cut_file():
        f = filedialog.askopenfilename(filetypes=media_types)
        if f:
            c_path.set(f)
            load_chapter_text()

    ttk.Label(tab_c, text="Media file:").grid(row=0, column=0, sticky="w")
    ttk.Entry(tab_c, textvariable=c_path).grid(row=0, column=1, sticky="ew", padx=4)
    ttk.Button(tab_c, text="Browse...", command=pick_cut_file).grid(row=0, column=2)
    chapter_info = tk.StringVar(value="Pick a file. Its chapters.txt (same folder) is loaded here.")
    ttk.Label(tab_c, textvariable=chapter_info, foreground="gray").grid(
        row=1, column=0, columnspan=3, sticky="w", pady=(8, 2))
    chapter_box = tk.Text(tab_c, height=8, font=("Consolas", 10), undo=True)
    chapter_box.grid(row=2, column=0, columnspan=3, sticky="nsew")
    chapter_box.insert("1.0", template)
    ttk.Label(tab_c, text="Chapters to keep, in order:").grid(row=3, column=0, sticky="w", pady=(8, 0))
    ttk.Entry(tab_c, textvariable=order_var, width=20).grid(row=3, column=1, sticky="w", padx=4, pady=(8, 0))
    ttk.Label(tab_c, text="e.g. 4,14,7", foreground="gray").grid(row=3, column=2, sticky="w", pady=(8, 0))

    def on_cut():
        try:
            files = find_media(clean_path(c_path.get()))
            if len(files) != 1:
                raise UserError("Pick one file (not a folder) for cutting.")
            media = files[0]
            text = chapter_box.get("1.0", "end").strip() + "\n"
            chapters = parse_chapters(text)
            wanted = parse_order(order_var.get())
            missing = [n for n in wanted if n not in chapters]
            if missing:
                raise UserError(f"These chapters are not in the list: {missing}")
        except UserError as e:
            messagebox.showerror("Problem", str(e))
            return
        saved = media.parent / CHAPTER_FILE_NAME
        saved.write_text(text, encoding="utf-8")
        chapter_info.set(f"Saved {saved}")
        start_job(cut_chapters, media, wanted, chapters)

    b = ttk.Button(tab_c, text="Save chapters and cut", command=on_cut)
    b.grid(row=4, column=0, columnspan=3, sticky="w", pady=(12, 0))
    action_buttons.append(b)
    tab_c.columnconfigure(1, weight=1)
    tab_c.rowconfigure(2, weight=1)

    # ---------- Tab 3: Merge files ----------
    tab_m = ttk.Frame(notebook, padding=10)
    notebook.add(tab_m, text="Merge files")
    merge_list = []
    ttk.Label(tab_m, text="Files are joined from top to bottom. Use Up/Down to change the order."
              ).grid(row=0, column=0, columnspan=2, sticky="w")
    list_box = tk.Listbox(tab_m, height=8, selectmode="extended", activestyle="none")
    list_box.grid(row=1, column=0, sticky="nsew", pady=4)

    def refresh(select=None):
        list_box.delete(0, "end")
        for n, f in enumerate(merge_list, 1):
            list_box.insert("end", f"{n}.  {f.name}    ({f.parent})")
        for i in select or []:
            list_box.selection_set(i)

    def add_files():
        for f in filedialog.askopenfilenames(filetypes=media_types):
            merge_list.append(Path(f))
        refresh()

    def remove_files():
        for i in sorted(list_box.curselection(), reverse=True):
            del merge_list[i]
        refresh()

    def move(step):
        sel = list(list_box.curselection())
        if not sel:
            return
        if step < 0 and sel[0] == 0 or step > 0 and sel[-1] == len(merge_list) - 1:
            return
        for i in (sel if step < 0 else reversed(sel)):
            merge_list[i], merge_list[i + step] = merge_list[i + step], merge_list[i]
        refresh([i + step for i in sel])

    def sort_by_name():
        merge_list.sort(key=lambda p: [int(t) if t.isdigit() else t.lower()
                                       for t in re.split(r"(\d+)", p.name)])
        refresh()

    side = ttk.Frame(tab_m)
    side.grid(row=1, column=1, sticky="n", padx=(8, 0), pady=4)
    for text, cmd in [("Add files...", add_files), ("Remove", remove_files),
                      ("Up", lambda: move(-1)), ("Down", lambda: move(1)),
                      ("Sort by name", sort_by_name),
                      ("Clear", lambda: (merge_list.clear(), refresh()))]:
        ttk.Button(side, text=text, command=cmd, width=14).pack(fill="x", pady=1)
    ttk.Label(tab_m, foreground="gray",
              text="Same format (e.g. parts of one recording) → fast, no quality loss. "
                   "Different formats → converted (slower).").grid(
        row=2, column=0, columnspan=2, sticky="w")

    def on_merge():
        start_job(merge_files, list(merge_list))

    b = ttk.Button(tab_m, text="Merge", command=on_merge)
    b.grid(row=3, column=0, sticky="w", pady=(12, 0))
    action_buttons.append(b)
    tab_m.columnconfigure(0, weight=1)
    tab_m.rowconfigure(1, weight=1)

    # ---------- Tab 4: Split audiobook ----------
    # Find chapters (books without a chapter list inside) uses chapter_finder.py (same folder).
    try:
        import chapter_finder as cf
        cf_error = None
    except Exception as e:      # file missing or broken: the rest of the tab still works
        cf, cf_error = None, f"{type(e).__name__}: {e}"
    tab_s = ttk.Frame(notebook, padding=10)
    notebook.add(tab_s, text="Split audiobook")
    s_path = tk.StringVar()
    s_model_var = tk.StringVar(value=MODEL)
    s_lang_var = tk.StringVar(value=LANGUAGE)
    s_transcribe_var = tk.BooleanVar(value=True)
    s_redo_var = tk.BooleanVar(value=False)
    s_expected_var = tk.IntVar(value=0)
    s_find_transcribe_var = tk.BooleanVar(value=False)
    s_state = {"media": None, "chapters": [], "source": None}
    s_info = tk.StringVar(value="Pick an audiobook (.m4b, .m4a, .mp3). Its chapter list is read "
                               "from the file. No list inside? Click Find chapters.")
    def s_load(*_):
        tree.delete(*tree.get_children())
        s_state["media"], s_state["chapters"], s_state["source"] = None, [], None
        raw = s_path.get().strip()
        if not raw:
            return
        try:
            check_ffmpeg()
            media = clean_path(raw)
            if not media.is_file():
                raise UserError(f"File not found: {media}")
        except UserError as e:
            s_info.set(str(e))
            return
        s_state["media"] = media        # known even without chapters, for Find chapters
        try:
            chapters, source = read_chapters(media)
        except UserError as e:
            s_info.set(f"{e} Or click Find chapters." if cf else str(e))
            return
        notes = {}
        if source != "file" and cf:     # titles are kept as comments in chapters.txt
            notes = cf.titles_from_file(media.parent / CHAPTER_FILE_NAME)
            for c in chapters:
                if notes.get(c["n"], ("", ""))[0]:
                    c["title"] = notes[c["n"]][0]
        s_state["chapters"], s_state["source"] = chapters, source
        for c in chapters:
            found = "file" if source == "file" else (notes.get(c["n"], ("", ""))[1]
                                                     or CHAPTER_FILE_NAME)
            tree.insert("", "end", iid=str(c["n"]), values=(
                c["n"], c["title"], fmt_time(c["start"]), fmt_time(c["end"] - c["start"]), found))
        where = "the file's own chapter list" if source == "file" else CHAPTER_FILE_NAME
        s_info.set(f"{len(chapters)} chapters from {where}. Select some, or none for all. "
                   f"Output: {split_folder(media).name}")
    def s_pick():
        f = filedialog.askopenfilename(filetypes=[
            ("Audiobooks", "*.m4b *.m4a *.mp3 *.aac *.flac *.ogg *.wav"), ("All files", "*.*")])
        if f:
            s_path.set(f)
            s_load()
    def s_open():
        media = s_state["media"]
        if media and split_folder(media).is_dir():
            open_in_system(split_folder(media))
        elif media:
            open_in_system(media.parent)
    ttk.Label(tab_s, text="Audiobook:").grid(row=0, column=0, sticky="w")
    s_entry = ttk.Entry(tab_s, textvariable=s_path)
    s_entry.grid(row=0, column=1, columnspan=3, sticky="ew", padx=4)
    s_entry.bind("<Return>", s_load)
    ttk.Button(tab_s, text="Browse...", command=s_pick).grid(row=0, column=4)
    ttk.Button(tab_s, text="Open folder", command=s_open).grid(row=0, column=5, padx=(4, 0))
    ttk.Label(tab_s, textvariable=s_info, foreground="gray").grid(
        row=1, column=0, columnspan=6, sticky="w", pady=(8, 2))
    tree_frame = ttk.Frame(tab_s)
    tree_frame.grid(row=2, column=0, columnspan=6, sticky="nsew")
    tree = ttk.Treeview(tree_frame, columns=("n", "title", "start", "length", "found"),
                        show="headings", height=7, selectmode="extended")
    for col, text, width, anchor in [("n", "#", 40, "e"), ("title", "Title", 380, "w"),
                                     ("start", "Start", 70, "e"), ("length", "Length", 70, "e"),
                                     ("found", "Found by", 130, "w")]:
        tree.heading(col, text=text)
        tree.column(col, width=width, anchor=anchor, stretch=(col == "title"))
    tree_scroll = ttk.Scrollbar(tree_frame, command=tree.yview)
    tree.configure(yscrollcommand=tree_scroll.set)
    tree.pack(side="left", fill="both", expand=True)
    tree_scroll.pack(side="right", fill="y")
    s_opts = ttk.Frame(tab_s)
    s_opts.grid(row=3, column=0, columnspan=6, sticky="w", pady=(8, 0))
    ttk.Checkbutton(s_opts, text="Transcribe each chapter (.srt + .txt)",
                    variable=s_transcribe_var).pack(side="left", padx=(0, 12))
    ttk.Label(s_opts, text="Model:").pack(side="left")
    ttk.Combobox(s_opts, textvariable=s_model_var, width=8, state="readonly",
                 values=["tiny", "base", "small", "medium", "large"]).pack(side="left", padx=(4, 12))
    ttk.Label(s_opts, text="Language:").pack(side="left")
    ttk.Entry(s_opts, textvariable=s_lang_var, width=5).pack(side="left", padx=(4, 12))
    ttk.Checkbutton(s_opts, text="Redo finished chapters",
                    variable=s_redo_var).pack(side="left")
    # ---- No chapter list inside: find the chapters, check them, then split ----
    def on_find():
        global MODEL, LANGUAGE
        media = s_state["media"]
        if cf is None:
            messagebox.showerror("Problem", "Find chapters needs chapter_finder.py in the same "
                                            f"folder as this script.\nProblem: {cf_error}")
            return
        if not media:
            messagebox.showerror("Problem", "Pick an audiobook first.")
            return
        if s_state["source"] == "file":
            messagebox.showinfo("Already has chapters", "This audiobook has a chapter list "
                                "inside, so Find chapters is not needed.")
            return
        try:
            expected = max(0, int(s_expected_var.get()))
        except (tk.TclError, ValueError):
            messagebox.showerror("Problem", "Chapters expected must be a whole number "
                                            "(0 = find out).")
            return
        txt = media.parent / CHAPTER_FILE_NAME
        if txt.exists() and not messagebox.askyesno(
                "Replace chapters.txt?", f"{txt} already exists.\n\nFind the chapters again "
                f"and replace it? The old file is kept as {cf.BACKUP_NAME}."):
            return
        MODEL = s_model_var.get()
        LANGUAGE = s_lang_var.get().strip() or "en"
        folders = [TRANSCRIPT_FOLDER] if TRANSCRIPT_FOLDER else []
        transcribe_first = s_find_transcribe_var.get()
        def job():
            try:
                if transcribe_first and not cf.find_transcripts(media, folders):
                    log("No transcript of this book yet. Transcribing it first (slow).")
                    transcribe_or_split([media], "text", ask_parts)
                chapters, how = cf.find_chapters(media, expected, folders)
                saved = cf.save_chapters(media, chapters, how, CHAPTER_FILE_NAME)
            except cf.UserError as e:
                raise UserError(str(e))
            log(f"Saved {len(chapters)} chapters to {saved}")
            log("Check them: select a chapter and click Listen to start. "
                "Fix a start in Edit chapters.txt, then Reload.")
            root.after(0, s_load)
        start_job(job)
    def s_listen():
        media, sel = s_state["media"], tree.selection()
        if cf is None or not media or len(sel) != 1:
            messagebox.showinfo("Listen to start", "Select one chapter in the table first.")
            return
        c = next(c for c in s_state["chapters"] if str(c["n"]) == sel[0])
        def job():
            try:
                clip = cf.make_preview(media, c["start"], c["n"])
            except cf.UserError as e:
                raise UserError(str(e))
            open_in_system(clip)
        start_job(job)
    def s_edit():
        media = s_state["media"]
        txt = media.parent / CHAPTER_FILE_NAME if media else None
        if not txt or not txt.exists():
            messagebox.showinfo("Edit chapters.txt", "There is no chapters.txt next to this "
                                "audiobook yet. Click Find chapters first.")
            return
        open_in_system(txt)
    s_find = ttk.Frame(tab_s)
    s_find.grid(row=4, column=0, columnspan=6, sticky="w", pady=(8, 0))
    b = ttk.Button(s_find, text="Find chapters", command=on_find)
    b.pack(side="left", padx=(0, 12))
    action_buttons.append(b)
    ttk.Label(s_find, text="Chapters expected (0 = find out):").pack(side="left")
    ttk.Spinbox(s_find, from_=0, to=300, textvariable=s_expected_var, width=5).pack(
        side="left", padx=(4, 12))
    ttk.Checkbutton(s_find, text="No transcript yet? Transcribe the book first (slow)",
                    variable=s_find_transcribe_var).pack(side="left")
    s_check = ttk.Frame(tab_s)
    s_check.grid(row=5, column=0, columnspan=6, sticky="w", pady=(6, 0))
    b = ttk.Button(s_check, text="Listen to start", command=s_listen)
    b.pack(side="left", padx=(0, 8))
    action_buttons.append(b)
    ttk.Button(s_check, text="Edit chapters.txt", command=s_edit).pack(side="left", padx=(0, 8))
    ttk.Button(s_check, text="Reload", command=s_load).pack(side="left")
    ttk.Label(s_check, foreground="gray",
              text="  Found chapters are suggestions: check a few before you split.").pack(
        side="left")
    def on_split():
        global MODEL, LANGUAGE
        media, chapters = s_state["media"], s_state["chapters"]
        if not media or not chapters:
            messagebox.showerror("Problem", "Pick an audiobook with chapters first. "
                                            "No chapter list inside? Click Find chapters.")
            return
        chosen = {int(i) for i in tree.selection()}
        if chosen:
            chapters = [c for c in chapters if c["n"] in chosen]
        MODEL = s_model_var.get()
        LANGUAGE = s_lang_var.get().strip() or "en"
        def job():
            saved = save_chapter_list(media, s_state["chapters"])
            if saved:
                log(f"Saved the chapter list to {saved}")
            split_audiobook(media, chapters, s_transcribe_var.get(), s_redo_var.get(),
                            len(s_state["chapters"]))
        start_job(job)
    b = ttk.Button(tab_s, text="Split into chapters", command=on_split)
    b.grid(row=6, column=0, columnspan=2, sticky="w", pady=(12, 0))
    action_buttons.append(b)
    ttk.Label(tab_s, foreground="gray",
              text="Each chapter → 01_Title.mp3 + 01_Title.srt + 01_Title.txt").grid(
        row=6, column=2, columnspan=4, sticky="w", pady=(12, 0))
    tab_s.columnconfigure(1, weight=1)
    tab_s.rowconfigure(2, weight=1)
    # ---------- Tab 5: EPUB to audio (uses epub_to_audio.py) ----------
    tab_e = ttk.Frame(notebook, padding=10)
    notebook.add(tab_e, text="EPUB to audio")
    if e2a is None:
        ttk.Label(tab_e, foreground="red", wraplength=760, justify="left",
                  text="This tab needs epub_to_audio.py in the same folder as this script.\n"
                       f"Problem: {E2A_ERROR}").pack(anchor="w")
    else:
        e_epub = tk.StringVar()
        e_folder = tk.StringVar()
        e_voice = tk.StringVar(value=e2a.DEFAULT_VOICE)
        e_speed = tk.DoubleVar(value=e2a.DEFAULT_SPEED)
        e_wpl = tk.IntVar(value=e2a.TTS_WORDS_PER_SUBTITLE)
        e_format = tk.StringVar(value="mp3")
        e_numbers = tk.BooleanVar(value=e2a.NUMBERS_TO_WORDS)
        e_align = tk.BooleanVar(value=False)
        e_align_model = tk.StringVar(value=e2a.ALIGN_MODEL)
        e_redo = tk.BooleanVar(value=False)
        # Figure captions: the label shown in the window -> the value for epub_to_audio.py
        caption_choices = {"Read as is": "read",
                           "Announce (pause before and after)": "announce",
                           "Skip": "skip"}
        caption_default = getattr(e2a, "FIGURE_CAPTIONS", "read")
        e_captions = tk.StringVar(value=next(
            (k for k, v in caption_choices.items() if v == caption_default), "Read as is"))
        e_info = tk.StringVar()

        def e_folder_path():
            raw = e_folder.get().strip()
            return clean_path(raw) if raw else None

        def e_refresh(*_):
            e_list.delete(0, "end")
            try:
                folder = e_folder_path()
            except UserError:
                folder = None
            if folder and folder.is_dir():
                for f in sorted(folder.glob("*.txt")):
                    e_list.insert("end", f.name)
                e_info.set(f"{e_list.size()} chapter file(s). Select some, or none for all. "
                           "Edit the .txt files to remove text you don't want read.")
            else:
                e_info.set("Step 1: pick an EPUB and click Extract. "
                           "Or pick a chapter folder you extracted before.")

        def e_pick_epub():
            f = filedialog.askopenfilename(filetypes=[("EPUB books", "*.epub"),
                                                      ("All files", "*.*")])
            if f:
                e_epub.set(f)
                folder = e2a.default_text_dir(Path(f))
                if any(folder.glob("*.txt")):      # extracted before: just load it
                    e_folder.set(str(folder))
                    e_refresh()

        def e_pick_folder():
            f = filedialog.askdirectory()
            if f:
                e_folder.set(f)
                e_refresh()

        def e_open():
            try:
                folder = e_folder_path()
            except UserError:
                folder = None
            if folder and folder.is_dir():
                audio = folder / "_audio"
                open_in_system(audio if audio.is_dir() else folder)

        ttk.Label(tab_e, text="1. EPUB book:").grid(row=0, column=0, sticky="w")
        ttk.Entry(tab_e, textvariable=e_epub).grid(row=0, column=1, columnspan=3,
                                                   sticky="ew", padx=4)
        ttk.Button(tab_e, text="Browse...", command=e_pick_epub).grid(row=0, column=4)

        def on_extract():
            try:
                epub = clean_path(e_epub.get())
                if epub.suffix.lower() != ".epub" or not epub.is_file():
                    raise UserError("Pick an .epub file first.")
            except UserError as e:
                messagebox.showerror("Problem", str(e))
                return
            folder = e2a.default_text_dir(epub)
            if any(folder.glob("*.txt")):
                e_folder.set(str(folder))
                e_refresh()
                messagebox.showinfo("Already extracted",
                                    f"Loaded the chapters in:\n{folder}\n\n"
                                    "Your edits are kept. To extract again, "
                                    "delete that folder first.")
                return

            def job():
                out = e2a.extract_epub(epub)
                root.after(0, lambda: (e_folder.set(str(out)), e_refresh()))

            start_job(job, needs_ffmpeg=False)

        b = ttk.Button(tab_e, text="Extract chapters", command=on_extract)
        b.grid(row=0, column=5, padx=(4, 0))
        action_buttons.append(b)

        ttk.Label(tab_e, text="2. Chapter folder:").grid(row=1, column=0, sticky="w",
                                                        pady=(6, 0))
        e_folder_entry = ttk.Entry(tab_e, textvariable=e_folder)
        e_folder_entry.grid(row=1, column=1, columnspan=3, sticky="ew", padx=4, pady=(6, 0))
        e_folder_entry.bind("<FocusOut>", e_refresh)
        e_folder_entry.bind("<Return>", e_refresh)
        ttk.Button(tab_e, text="Browse...", command=e_pick_folder).grid(row=1, column=4,
                                                                       pady=(6, 0))
        ttk.Button(tab_e, text="Open folder", command=e_open).grid(row=1, column=5,
                                                                  padx=(4, 0), pady=(6, 0))
        ttk.Label(tab_e, textvariable=e_info, foreground="gray").grid(
            row=2, column=0, columnspan=6, sticky="w", pady=(6, 2))

        e_list_frame = ttk.Frame(tab_e)
        e_list_frame.grid(row=3, column=0, columnspan=6, sticky="nsew")
        e_list = tk.Listbox(e_list_frame, height=6, selectmode="extended", activestyle="none")
        e_list_scroll = ttk.Scrollbar(e_list_frame, command=e_list.yview)
        e_list.configure(yscrollcommand=e_list_scroll.set)
        e_list.pack(side="left", fill="both", expand=True)
        e_list_scroll.pack(side="right", fill="y")

        e_opts = ttk.Frame(tab_e)
        e_opts.grid(row=4, column=0, columnspan=6, sticky="w", pady=(8, 0))
        ttk.Label(e_opts, text="3. Voice:").pack(side="left")
        ttk.Combobox(e_opts, textvariable=e_voice, width=12,
                     values=e2a.ENGLISH_VOICES).pack(side="left", padx=(4, 12))
        ttk.Label(e_opts, text="Speed:").pack(side="left")
        ttk.Spinbox(e_opts, from_=0.5, to=2.0, increment=0.05, textvariable=e_speed,
                    width=5).pack(side="left", padx=(4, 12))
        ttk.Label(e_opts, text="Words per subtitle (0 = sentence):").pack(side="left")
        ttk.Spinbox(e_opts, from_=0, to=20, textvariable=e_wpl, width=4).pack(
            side="left", padx=(4, 12))
        ttk.Label(e_opts, text="Format:").pack(side="left")
        ttk.Combobox(e_opts, textvariable=e_format, width=5, state="readonly",
                     values=["mp3", "wav"]).pack(side="left", padx=(4, 0))

        e_checks = ttk.Frame(tab_e)
        e_checks.grid(row=5, column=0, columnspan=6, sticky="w", pady=(6, 0))
        ttk.Checkbutton(e_checks, text="Numbers as words (keeps subtitles in sync)",
                        variable=e_numbers).pack(side="left", padx=(0, 12))
        ttk.Checkbutton(e_checks, text="Exact timing with Whisper (slower):",
                        variable=e_align).pack(side="left")
        ttk.Combobox(e_checks, textvariable=e_align_model, width=7, state="readonly",
                     values=["tiny", "base", "small"]).pack(side="left", padx=(4, 12))
        ttk.Checkbutton(e_checks, text="Redo finished chapters",
                        variable=e_redo).pack(side="left")

        e_caps = ttk.Frame(tab_e)
        e_caps.grid(row=6, column=0, columnspan=6, sticky="w", pady=(6, 0))
        ttk.Label(e_caps, text="Figure captions:").pack(side="left")
        ttk.Combobox(e_caps, textvariable=e_captions, width=32, state="readonly",
                     values=list(caption_choices)).pack(side="left", padx=(4, 12))
        ttk.Label(e_caps, foreground="gray",
                  text="Lines such as \"Figure 1: ...\" or \"Table 4\". The .txt files are not changed."
                  ).pack(side="left")

        def e_chosen():
            folder = e_folder_path()
            if not folder or not folder.is_dir():
                raise UserError("Pick the chapter folder first (step 1 or 2).")
            names = [e_list.get(i) for i in e_list.curselection()]
            files = [folder / n for n in names] if names else sorted(folder.glob("*.txt"))
            if not files:
                raise UserError(f"No .txt chapter files in {folder}.")
            return files

        def e_voice_speed():
            voice = e_voice.get().strip()
            if not voice:
                raise UserError("Pick a voice.")
            try:
                speed = float(e_speed.get())
            except (tk.TclError, ValueError):
                raise UserError("Speed must be a number between 0.5 and 2.0.")
            e2a.check_speed(speed)
            return voice, speed

        def on_sample():
            try:
                files = e_chosen()
                voice, speed = e_voice_speed()
            except USER_ERRORS as e:
                messagebox.showerror("Problem", str(e))
                return
            captions = caption_choices[e_captions.get()]

            def job():
                made = e2a.make_samples(files[0], [voice], speed, e_format.get(),
                                        e_numbers.get(), captions)
                open_in_system(made[0])            # play it right away

            start_job(job, needs_ffmpeg=False)

        def on_speak():
            try:
                files = e_chosen()
                voice, speed = e_voice_speed()
                wpl = max(0, int(e_wpl.get()))
            except USER_ERRORS as e:
                messagebox.showerror("Problem", str(e))
                return
            except (tk.TclError, ValueError):
                messagebox.showerror("Problem", "Words per subtitle must be a whole number.")
                return
            align = e_align_model.get() if e_align.get() else None
            captions = caption_choices[e_captions.get()]
            start_job(e2a.speak_chapters, files, voice, speed, e_format.get(), None,
                      e_redo.get(), e_numbers.get(), wpl, align, captions, needs_ffmpeg=False)

        e_buttons = ttk.Frame(tab_e)
        e_buttons.grid(row=7, column=0, columnspan=6, sticky="w", pady=(12, 0))
        b = ttk.Button(e_buttons, text="Play a sample", command=on_sample)
        b.pack(side="left", padx=(0, 8))
        action_buttons.append(b)
        b = ttk.Button(e_buttons, text="Make audiobook", command=on_speak)
        b.pack(side="left")
        action_buttons.append(b)
        ttk.Label(e_buttons, foreground="gray",
                  text="  Output: <chapter folder>\\_audio (one audio + one .srt per chapter)"
                  ).pack(side="left")
        tab_e.columnconfigure(1, weight=1)
        tab_e.rowconfigure(3, weight=1)
        e_refresh()

    # ---------- Tab 6: Notes to audio (uses notes_to_audio.py) ----------
    tab_n = ttk.Frame(notebook, padding=10)
    notebook.add(tab_n, text="Notes to audio")
    if n2a is None:
        ttk.Label(tab_n, foreground="red", wraplength=760, justify="left",
                  text="This tab needs notes_to_audio.py and epub_to_audio.py in the same "
                       f"folder as this script.\nProblem: {N2A_ERROR}").pack(anchor="w")
    else:
        saved = n2a.load_settings()
        n_files = []
        n_voice = tk.StringVar(value=e2a.DEFAULT_VOICE)
        n_speed = tk.DoubleVar(value=e2a.DEFAULT_SPEED)
        n_wpl = tk.IntVar(value=e2a.TTS_WORDS_PER_SUBTITLE)
        n_format = tk.StringVar(value="mp3")
        n_numbers = tk.BooleanVar(value=e2a.NUMBERS_TO_WORDS)
        n_merge = tk.BooleanVar(value=False)
        n_redo = tk.BooleanVar(value=False)
        n_email_on = tk.BooleanVar(value=bool(saved.get("email_on", False)))
        n_attach = tk.BooleanVar(value=False)
        n_to = tk.StringVar(value=saved.get("to", ""))
        n_sender = tk.StringVar(value=saved.get("sender", ""))
        n_password = tk.StringVar()
        n_remember = tk.BooleanVar(value=False)
        n_types = [("Notes", "*.docx *.pdf *.txt *.md"), ("All files", "*.*")]

        ttk.Label(tab_n, text="1. Notes: Word (.docx), PDF, .txt or .md. "
                              "Each note becomes its own audio file.").grid(
            row=0, column=0, columnspan=2, sticky="w")
        n_list = tk.Listbox(tab_n, height=5, selectmode="extended", activestyle="none")
        n_list.grid(row=1, column=0, sticky="nsew", pady=4)

        def n_refresh():
            n_list.delete(0, "end")
            for f in n_files:
                n_list.insert("end", f"{f.name}    ({f.parent})")

        def n_add(paths):
            try:
                found = n2a.collect_notes(paths)
            except USER_ERRORS as e:
                messagebox.showerror("Problem", str(e))
                return
            known = {f.resolve() for f in n_files}
            n_files.extend(f for f in found if f.resolve() not in known)
            n_refresh()

        def n_add_files():
            picked = filedialog.askopenfilenames(filetypes=n_types)
            if picked:
                n_add(picked)

        def n_add_folder():
            folder = filedialog.askdirectory()
            if folder:
                n_add([folder])

        def n_remove():
            for i in sorted(n_list.curselection(), reverse=True):
                del n_files[i]
            n_refresh()

        def n_open():
            if n_files:
                out = n2a.out_dir_for(n_files[0])
                open_in_system(out if out.is_dir() else n_files[0].parent)

        n_side = ttk.Frame(tab_n)
        n_side.grid(row=1, column=1, sticky="n", padx=(8, 0), pady=4)
        for text, cmd in [("Add files...", n_add_files), ("Add folder...", n_add_folder),
                          ("Remove", n_remove),
                          ("Clear", lambda: (n_files.clear(), n_refresh())),
                          ("Open output folder", n_open)]:
            ttk.Button(n_side, text=text, command=cmd, width=18).pack(fill="x", pady=1)

        n_opts = ttk.Frame(tab_n)
        n_opts.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(n_opts, text="2. Voice:").pack(side="left")
        ttk.Combobox(n_opts, textvariable=n_voice, width=12,
                     values=e2a.ENGLISH_VOICES).pack(side="left", padx=(4, 12))
        ttk.Label(n_opts, text="Speed:").pack(side="left")
        ttk.Spinbox(n_opts, from_=0.5, to=2.0, increment=0.05, textvariable=n_speed,
                    width=5).pack(side="left", padx=(4, 12))
        ttk.Label(n_opts, text="Words per subtitle (0 = sentence):").pack(side="left")
        ttk.Spinbox(n_opts, from_=0, to=20, textvariable=n_wpl, width=4).pack(
            side="left", padx=(4, 12))
        ttk.Label(n_opts, text="Format:").pack(side="left")
        ttk.Combobox(n_opts, textvariable=n_format, width=5, state="readonly",
                     values=["mp3", "wav"]).pack(side="left", padx=(4, 0))

        n_checks = ttk.Frame(tab_n)
        n_checks.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Checkbutton(n_checks, text="Numbers as words", variable=n_numbers).pack(
            side="left", padx=(0, 12))
        ttk.Checkbutton(n_checks, text="Also merge all notes into one file",
                        variable=n_merge).pack(side="left", padx=(0, 12))
        ttk.Checkbutton(n_checks, text="Redo finished notes", variable=n_redo).pack(side="left")

        n_mail = ttk.LabelFrame(tab_n, text="3. Email a summary (optional)", padding=6)
        n_mail.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        n_mail_top = ttk.Frame(n_mail)
        n_mail_top.grid(row=0, column=0, columnspan=6, sticky="w")
        ttk.Checkbutton(n_mail_top, text="Email a summary when the audio is done",
                        variable=n_email_on).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(n_mail_top, text=f"Attach the audio (up to {n2a.ATTACH_LIMIT_MB} MB)",
                        variable=n_attach).pack(side="left")
        ttk.Label(n_mail, text="To:").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(n_mail, textvariable=n_to, width=40).grid(
            row=1, column=1, columnspan=3, sticky="w", padx=4, pady=(4, 0))
        ttk.Label(n_mail, text="any address; several: a@x.com, b@y.com", foreground="gray").grid(
            row=1, column=4, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(n_mail, text="From (Gmail):").grid(row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(n_mail, textvariable=n_sender, width=28).grid(
            row=2, column=1, sticky="w", padx=4, pady=(4, 0))
        ttk.Label(n_mail, text="App password:").grid(row=2, column=2, sticky="e", pady=(4, 0))
        ttk.Entry(n_mail, textvariable=n_password, width=20, show="•").grid(
            row=2, column=3, sticky="w", padx=4, pady=(4, 0))
        has_keyring = n2a.keyring_available()
        remember = ttk.Checkbutton(n_mail, variable=n_remember,
                                   text="Remember on this PC" if has_keyring
                                   else "Remember (needs keyring)")
        remember.grid(row=2, column=4, sticky="w", padx=(4, 8), pady=(4, 0))
        if not has_keyring:
            remember.state(["disabled"])
        ttk.Label(n_mail, foreground="gray", wraplength=820, justify="left",
                  text="Gmail needs an app password, not your normal password (see the README). "
                       "Leave From and the password empty to save a draft (.eml) instead.").grid(
            row=3, column=0, columnspan=6, sticky="w", pady=(4, 0))

        def n_voice_speed():
            voice = n_voice.get().strip()
            if not voice:
                raise UserError("Pick a voice.")
            try:
                speed = float(n_speed.get())
                wpl = max(0, int(n_wpl.get()))
            except (tk.TclError, ValueError):
                raise UserError("Speed must be a number (0.5 to 2.0) and words per subtitle "
                                "a whole number.")
            e2a.check_speed(speed)
            return voice, speed, wpl

        def n_mail_settings(required):
            """(to, sender, password) from the window. Saves To and From for next time."""
            to = n2a.parse_addresses(n_to.get())
            sender = n_sender.get().strip()
            if sender:
                n2a.parse_addresses(sender)
            if required and not to:
                raise UserError("Enter the email address to send the summary to.")
            password = n_password.get().strip() or None
            if password and n_remember.get() and sender:
                n2a.remember_password(sender, password)
            n2a.save_settings(to=n_to.get().strip(), sender=sender,
                              email_on=bool(n_email_on.get()))
            return to, sender or None, password

        def n_test_email():
            try:
                to, sender, password = n_mail_settings(required=True)
            except USER_ERRORS as e:
                messagebox.showerror("Problem", str(e))
                return
            start_job(n2a.send_test_email, to, sender, password, needs_ffmpeg=False)

        b = ttk.Button(n_mail, text="Send test email", command=n_test_email)
        b.grid(row=2, column=5, sticky="w", pady=(4, 0))
        action_buttons.append(b)

        def on_n_scripts():
            if not n_files:
                messagebox.showerror("Problem", "Add your notes first (Add files or Add folder).")
                return
            stems = n2a.stems_for(n_files)
            existing = [f for f in n_files if n2a.script_path_for(f, stems[f]).exists()]
            overwrite = False
            if existing:
                answer = messagebox.askyesnocancel(
                    "Scripts already exist",
                    f"{len(existing)} note(s) already have a script, maybe with your edits.\n\n"
                    "Yes: make them again (your edits are lost)\n"
                    "No: keep them, make only the missing ones")
                if answer is None:
                    return
                overwrite = answer
            start_job(n2a.make_scripts, list(n_files), overwrite, needs_ffmpeg=False)

        def on_n_audio():
            if not n_files:
                messagebox.showerror("Problem", "Add your notes first (Add files or Add folder).")
                return
            try:
                voice, speed, wpl = n_voice_speed()
                email_on = n_email_on.get()
                to, sender, password = n_mail_settings(required=email_on)
            except USER_ERRORS as e:
                messagebox.showerror("Problem", str(e))
                return
            start_job(n2a.notes_to_audio, list(n_files), voice, speed, n_format.get(),
                      n_redo.get(), n_numbers.get(), wpl, None, n_merge.get(),
                      to if email_on else None, sender, password, n_attach.get(),
                      needs_ffmpeg=False)

        n_buttons = ttk.Frame(tab_n)
        n_buttons.grid(row=5, column=0, columnspan=2, sticky="w", pady=(10, 0))
        b = ttk.Button(n_buttons, text="Make scripts (to review)", command=on_n_scripts)
        b.pack(side="left", padx=(0, 8))
        action_buttons.append(b)
        b = ttk.Button(n_buttons, text="Make audio", command=on_n_audio)
        b.pack(side="left")
        action_buttons.append(b)
        ttk.Label(n_buttons, foreground="gray",
                  text="  Output: <notes folder>\\_notes_audio. Make audio also makes missing "
                       "scripts; edited scripts are kept.").pack(side="left")
        tab_n.columnconfigure(0, weight=1)
        tab_n.rowconfigure(1, weight=1)

    # ---------- Log ----------
    status = tk.StringVar(value="Ready.")
    ttk.Label(root, textvariable=status).pack(anchor="w", padx=10)
    log_frame = ttk.Frame(root)
    log_frame.pack(fill="both", expand=True, padx=8, pady=(2, 8))
    log_box = tk.Text(log_frame, height=12, state="disabled", wrap="word",
                      font=("Consolas", 9), bg="#111", fg="#ddd")
    scroll = ttk.Scrollbar(log_frame, command=log_box.yview)
    log_box.configure(yscrollcommand=scroll.set)
    log_box.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")

    def on_close():
        if busy["on"] and not messagebox.askyesno(
                "Still working", "A job is still running. Close anyway? The job will stop."):
            return
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    pump_log()
    answer_part_requests()
    root.mainloop()


if __name__ == "__main__":
    try:
        if "--cli" in sys.argv:
            run_cli([a for a in sys.argv[1:] if a != "--cli"])
        else:
            run_gui()
    except UserError as e:
        sys.stdout = sys.__stdout__
        raise SystemExit(str(e))
    except KeyboardInterrupt:
        raise SystemExit("\nStopped.")
