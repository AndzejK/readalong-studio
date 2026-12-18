"""
Notes to audio with Kokoro TTS: Word (.docx), PDF, .txt and .md notes -> .mp3 + .srt.
Part of readalong-studio. Use it in the window (Transcript-generator-widget.py, tab
"Notes to audio"), or in the terminal:

Step 1 - make the speakable scripts (check and edit them after this):
    python notes_to_audio.py script "My notes.docx" "Article.pdf"
Step 2 - make the audio (missing scripts are made first; your edited scripts are kept):
    python notes_to_audio.py speak "My notes.docx" "Article.pdf" --merge --email me@gmail.com
Check the email setup:
    python notes_to_audio.py test-email me@gmail.com --sender me@gmail.com

Needs: epub_to_audio.py in the same folder (the Kokoro engine), python-docx for .docx,
pdfplumber for .pdf. MP3 output and merging need ffmpeg on PATH.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import smtplib
import socket
import ssl
import subprocess
import sys
import unicodedata
from email.message import EmailMessage
from pathlib import Path

import epub_to_audio as e2a

UserError = e2a.UserError      # one error type for both files

# ---- Notes settings (change these to set new defaults) ----
NOTE_EXTENSIONS = {".docx", ".pdf", ".txt", ".md"}
OUT_FOLDER_NAME = "_notes_audio"     # My notes.docx -> _notes_audio\My notes.mp3
TABLE_MAX_ROWS = 12                  # bigger tables are skipped (you can turn them back on)
PAUSE_ITEM = 0.35                    # seconds of silence after each list item
PRONUNCIATION_FILE = "pronunciations.txt"
MERGED_NAME = "notes_merged_{date}"  # name of the merged file (without extension)

# ---- Email settings ----
SMTP_HOST = "smtp.gmail.com"         # Outlook.com: smtp-mail.outlook.com
SMTP_PORT = 587                      # 587 = STARTTLS, 465 = SSL
ATTACH_LIMIT_MB = 20                 # Gmail allows 25 MB per email
PASSWORD_ENV = "READALONG_SMTP_PASSWORD"
KEYRING_SERVICE = "readalong-studio-email"
SETTINGS_FILE = Path.home() / ".readalong-studio" / "email.json"   # no password in here

NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

SCRIPT_HELP = ("-- Lines starting with -- are not read. '# ' starts a heading, '- ' a list "
               "item. Edit freely, save, then click Make audio.")


def say(message):
    print(message, flush=True)


# =====================================================================
# Reading notes -> blocks
# block = ("heading", text) | ("para", text) | ("item", text) | ("table", rows)
# =====================================================================
def _lines_of(text):
    return [l.strip() for l in (text or "").split("\n") if l.strip()]


def read_docx(path):
    """Word file -> blocks, in document order (paragraphs and tables)."""
    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError:
        raise UserError("Word files need python-docx. Turn on your Python environment and "
                        "run: python -m pip install -U python-docx")
    try:
        d = docx.Document(str(path))
    except Exception as e:
        raise UserError(f"Cannot open {Path(path).name}. Is it a real .docx file? ({e})")
    blocks = []
    title = (d.core_properties.title or "").strip()
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            style = (p.style.name if p.style is not None else "") or ""
            p_pr = p._p.pPr
            numbered = p_pr is not None and p_pr.numPr is not None
            for line in _lines_of(p.text):
                if style.startswith(("Heading", "Title", "Subtitle")):
                    blocks.append(("heading", line))
                elif numbered or style.startswith("List"):
                    blocks.append(("item", line))
                else:
                    blocks.append(("para", line))
        elif tag == "tbl":
            t = Table(child, d)
            rows = []
            for row in t.rows:
                cells, seen = [], set()
                for cell in row.cells:            # merged cells repeat: keep them once
                    if id(cell._tc) in seen:
                        continue
                    seen.add(id(cell._tc))
                    cells.append("; ".join(_lines_of(cell.text)))
                rows.append(cells)
            blocks.append(("table", rows))
    return title, blocks


_BULLET = re.compile(r"^(?:[•●▪◦‣∙·\-–*]|\(?\d{1,2}[.)]|\(?[a-zA-Z][.)])\s+")
_PAGE_NUMBER = re.compile(r"^(?:page\s*)?[-–]?\s*\d{1,4}\s*(?:of\s*\d{1,4})?\s*[-–]?$", re.I)


def read_pdf(path):
    """Text PDF -> blocks. Headings are found by a bigger font, tables by pdfplumber.
    Repeated headers/footers and page numbers are dropped."""
    try:
        import pdfplumber
    except ImportError:
        raise UserError("PDF files need pdfplumber. Turn on your Python environment and "
                        "run: python -m pip install -U pdfplumber")
    pages = []          # per page: [("line", text, size, x0, x1) | ("table", rows)]
    try:
        pdf = pdfplumber.open(str(path))
    except Exception as e:
        raise UserError(f"Cannot open {Path(path).name}. Is it a real PDF without a "
                        f"password? ({e})")
    with pdf:
        title = str((pdf.metadata or {}).get("Title") or "").strip()
        for page in pdf.pages:
            px0, ptop, px1, pbottom = page.bbox
            items, y = [], ptop
            try:
                tables = sorted(page.find_tables(), key=lambda t: t.bbox[1])
            except Exception:
                tables = []

            def add_lines(top, bottom):
                if bottom - top < 2:
                    return
                band = page.crop((px0, max(top, ptop), px1, min(bottom, pbottom)))
                for ln in band.extract_text_lines(return_chars=True):
                    sizes = [c.get("size", 0) for c in ln.get("chars", [])] or [0]
                    text = re.sub(r"^\(cid:\d+\)\s*", "• ", ln["text"].strip())  # unknown
                    text = re.sub(r"\(cid:\d+\)", "", text).strip()               # glyphs
                    items.append(("line", text, max(sizes), ln["x0"], ln["x1"]))

            for t in tables:
                x0, top, x1, bottom = t.bbox
                if top < y:            # overlapping tables: skip the second
                    continue
                add_lines(y, top)
                rows = [[re.sub(r"\s+", " ", c or "").strip() for c in r] for r in t.extract()]
                items.append(("table", rows))
                y = bottom
            add_lines(y, pbottom)
            pages.append(items)

    text_chars = sum(len(i[1]) for p in pages for i in p if i[0] == "line")
    if pages and text_chars < 20 * len(pages):
        raise UserError(f"{Path(path).name} looks like a scanned PDF (pictures of pages). "
                        "Scanned PDFs are not supported yet: they need text recognition (OCR).")

    # Repeated headers and footers: the same first/last lines on many pages
    def norm(s):
        return re.sub(r"\d+", "#", s.lower()).strip()
    edge_count = {}
    for p in pages:
        lines = [i for i in p if i[0] == "line" and i[1]]
        for key in {norm(i[1]) for i in lines[:2] + lines[-2:]}:     # once per page
            edge_count[key] = edge_count.get(key, 0) + 1
    need = max(2, -(-len(pages) * 6 // 10))                            # 60% of the pages
    repeated = {k for k, n in edge_count.items() if len(pages) >= 2 and n >= need}

    flat = []
    for p in pages:
        for i in p:
            if i[0] == "line":
                if not i[1] or _PAGE_NUMBER.match(i[1]) or norm(i[1]) in repeated:
                    continue
            flat.append(i)

    sizes = {}
    for i in flat:
        if i[0] == "line":
            key = round(i[2], 1)
            sizes[key] = sizes.get(key, 0) + len(i[1])
    body = max(sizes, key=sizes.get) if sizes else 0
    right = sorted(i[4] for i in flat if i[0] == "line")
    right_edge = right[int(len(right) * 0.9)] if right else 0
    left = sorted(i[3] for i in flat if i[0] == "line")
    left_edge = left[int(len(left) * 0.1)] if left else 0
    full_width = max(1.0, right_edge - left_edge)

    blocks, para, kind = [], "", "para"

    def flush():
        nonlocal para, kind
        if para.strip():
            blocks.append((kind, para.strip()))
        para, kind = "", "para"

    for i in flat:
        if i[0] == "table":
            flush()
            blocks.append(i)
            continue
        _, text, size, x0, x1 = i
        if body and size >= body * 1.15 and len(text.split()) <= 12:
            flush()
            if blocks and blocks[-1][0] == "heading":       # heading on two lines
                blocks[-1] = ("heading", blocks[-1][1] + " " + text)
            else:
                blocks.append(("heading", text))
            continue
        bullet = _BULLET.match(text)
        if bullet:
            flush()
            kind, para = "item", text[bullet.end():]
        elif para.endswith("-") and text[:1].islower():        # infor- mation
            para = para[:-1] + text
        else:
            para = (para + " " + text) if para else text
        short = (x1 - left_edge) < 0.75 * full_width
        if short and re.search(r"[.!?:;)”\"]$", text):
            flush()
    flush()
    return title, blocks


def read_text(path):
    """.txt or .md -> blocks. Each line is its own paragraph (notes style).
    Markdown headings, lists and | tables | are understood."""
    raw = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    blocks, table = [], []
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 3:
            if not re.fullmatch(r"[|:\-\s]+", s):         # skip |---|---| lines
                table.append([c.strip() for c in s.strip("|").split("|")])
            continue
        if table:
            blocks.append(("table", table))
            table = []
        if not s:
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", s)
        if m:
            blocks.append(("heading", m.group(2)))
            continue
        bullet = _BULLET.match(s)
        if bullet:
            blocks.append(("item", s[bullet.end():]))
        else:
            blocks.append(("para", s))
    if table:
        blocks.append(("table", table))
    return "", blocks


def read_note(path):
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".docx":
        return read_docx(path)
    if ext == ".pdf":
        return read_pdf(path)
    if ext in (".txt", ".md"):
        return read_text(path)
    if ext == ".doc":
        raise UserError(f"{path.name} is an old Word file (.doc). Open it in Word and use "
                        "File > Save As > Word Document (.docx).")
    raise UserError(f"Unsupported file type: {path.name}. Use .docx, .pdf, .txt or .md.")


# =====================================================================
# Blocks -> speakable script
# =====================================================================
_URL = re.compile(r"(?:https?://|www\.)[^\s<>\"')\]]+", re.I)
_MD_LINK = re.compile(r"\[([^\]]+)\]\((?:https?://|www\.)[^)]+\)")
_CODE_CHARS = set("{}<>;=\\/_|$#@^~`[]")


def _domain(url):
    host = re.sub(r"^(?:https?://)?(?:www\.)?", "", url, flags=re.I).split("/")[0]
    return host.split(":")[0].rstrip(".,;")


def speakable(text):
    """Clean one line of note text so it sounds natural when read aloud."""
    text = e2a.clean_text(text)
    text = _MD_LINK.sub(r"\1", text)                        # [text](url) -> text
    text = _URL.sub(lambda m: f"link to {_domain(m.group(0))}", text)
    text = re.sub(r"(\*\*|__|`)", "", text)                  # markdown bold / code marks
    text = text.replace("°C", " degrees Celsius").replace("°F", " degrees Fahrenheit")
    text = text.replace("°", " degrees").replace("&", " and ")
    text = re.sub(r"\s*(?:->|→|=>)\s*", " to ", text)
    text = "".join(ch for ch in text                         # emojis and pictographs
                   if unicodedata.category(ch) not in ("So", "Cs", "Co")
                   and ord(ch) not in (0xFE0F, 0x200D))
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"\s+([,.;:!?])", r"\1", text).strip()


def looks_like_code(text):
    """Code, log lines and long paths are not nice to listen to."""
    if len(text) < 25:
        return False
    odd = sum(ch in _CODE_CHARS for ch in text)
    return odd / len(text) > 0.12 or text.count("\\") >= 3


def _sentence(text):
    text = text.strip().rstrip(".;:,")
    return text + "." if text else ""


def table_lines(rows):
    """A table -> (spoken lines, comment lines). Small tables are read row by row.
    Big tables are skipped: their rows are kept as comments you can turn back on."""
    rows = [[speakable(c) for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return [], []
    ncols = max(len(r) for r in rows)
    keep = [j for j in range(ncols) if any(j < len(r) and r[j] for r in rows)]
    rows = [[r[j] if j < len(r) else "" for j in keep] for r in rows]
    ncols = len(keep)

    first = rows[0]
    # A header row: short labels without digits ("Book | Author | Status").
    # Two-column tables are usually "label | value" pairs, so they need 3+ rows.
    has_header = (len(rows) >= (3 if ncols == 2 else 2) and all(first)
                  and all(len(c) <= 40 and not re.search(r"\d", c) for c in first))
    header, data = (first, rows[1:]) if has_header else (None, rows)
    n = len(data)

    if ncols == 1:
        spoken = [f"- {_sentence(r[0])}" for r in data if r[0]]
        intro = []
    elif header:
        cols = ", ".join(header[:-1]) + " and " + header[-1]
        intro = [f"A table with {n} row{'s' if n != 1 else ''}: {cols}."]
        spoken = [" ".join(_sentence(f"{h}: {v}") for h, v in zip(header, r) if v)
                  for r in data]
    elif ncols == 2:
        intro = []
        spoken = [_sentence(f"{r[0]}: {r[1]}") if r[0] and r[1] else _sentence(r[0] or r[1])
                  for r in data]
    else:
        intro = [f"A table with {n} row{'s' if n != 1 else ''}."]
        spoken = [_sentence(", ".join(c for c in r if c)) for r in data]
    spoken = [s for s in spoken if s.strip("- ")]

    if n > TABLE_MAX_ROWS:
        note = (f"-- Table with {n} rows and {ncols} columns: skipped. To read it, delete "
                "the next line and remove '-- ' from the rows below.")
        return [note, f"A table with {n} rows, skipped."], \
               [f"-- {s}" for s in intro + spoken]
    return intro + spoken, []


_JUNK_TITLE = re.compile(r"^(\(?anonymous\)?|untitled|document\d*|microsoft (word|powerpoint)"
                         r" - .*|.*\.(docx?|pdf|txt))$", re.I)


def note_title(source, title, blocks):
    if title and not _JUNK_TITLE.match(title.strip()):
        return speakable(title)
    for kind, value in blocks[:3]:
        if kind == "heading":
            return speakable(value)
    return Path(source).stem.replace("_", " ").strip()


def make_script(source, script_path):
    """Read a note and write the speakable, editable script. Returns a short summary."""
    title, blocks = read_note(source)
    title = note_title(source, title, blocks)
    out = [SCRIPT_HELP, f"# {title}"]
    stats = {"tables": 0, "skipped_tables": 0, "code": 0}
    skip_first_heading = True
    for kind, value in blocks:
        if kind == "table":
            stats["tables"] += 1
            spoken, comments = table_lines(value)
            if comments:
                stats["skipped_tables"] += 1
            out += spoken + comments
            continue
        text = speakable(value)
        if not text:
            continue
        if kind == "heading":
            if skip_first_heading and text == title:      # already the title
                skip_first_heading = False
                continue
            out.append(f"# {text}")
        elif looks_like_code(text):
            stats["code"] += 1
            out.append(f"-- (code, log or path - not read) {text}")
        elif kind == "item":
            out.append(f"- {text}")
        else:
            out.append(text)
        skip_first_heading = False
    words = sum(len(l.split()) for l in out[1:] if not l.startswith("--"))
    if words < 2:
        raise UserError(f"No text found in {Path(source).name}.")
    Path(script_path).parent.mkdir(parents=True, exist_ok=True)
    Path(script_path).write_text("\n".join(out) + "\n", encoding="utf-8")
    return {"title": title, "words": words, **stats}


# =====================================================================
# Files and folders
# =====================================================================
def collect_notes(paths):
    """Files and folders -> note files (top level of each folder; Word temp files skipped)."""
    found = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            found += sorted(f for f in p.iterdir() if f.is_file()
                            and f.suffix.lower() in NOTE_EXTENSIONS | {".doc"}
                            and not f.name.startswith("~$")          # Word temp files
                            and f.name.lower() != PRONUNCIATION_FILE.lower())
        elif p.is_file():
            found.append(p)
        else:
            raise UserError(f"Not found: {p}")
    if not found:
        raise UserError("No notes found. Add .docx, .pdf, .txt or .md files.")
    out, seen = [], set()
    for f in found:
        if f.resolve() not in seen:
            seen.add(f.resolve())
            out.append(f)
    return out


def out_dir_for(source):
    return Path(source).parent / OUT_FOLDER_NAME


def stems_for(sources):
    """Output name for each note. Same name, different type: 'notes_pdf', 'notes_docx'."""
    count = {}
    for s in sources:
        key = (out_dir_for(s), s.stem.lower())
        count[key] = count.get(key, 0) + 1
    return {s: (s.stem + "_" + s.suffix.lower().lstrip(".")
                if count[(out_dir_for(s), s.stem.lower())] > 1 else s.stem) for s in sources}


def script_path_for(source, stem):
    return out_dir_for(source) / f"{stem}.txt"


def make_scripts(sources, overwrite=False):
    """Step 1: one editable script per note, in <notes folder>\\_notes_audio."""
    sources = collect_notes(sources)
    stems = stems_for(sources)
    made = []
    for src in sources:
        script = script_path_for(src, stems[src])
        if script.exists() and not overwrite:
            say(f"  {script.name} - already there (your edits are kept)")
            made.append(script)
            continue
        info = make_script(src, script)
        extra = []
        if info["tables"]:
            extra.append(f"{info['tables']} table(s)"
                         + (f", {info['skipped_tables']} skipped" if info["skipped_tables"] else ""))
        if info["code"]:
            extra.append(f"{info['code']} code line(s) not read")
        say(f"  {src.name} -> {script.name}  ({info['words']} words"
            + (", " + ", ".join(extra) if extra else "") + ")")
        made.append(script)
    say(f"\nScripts are in: {made[0].parent}")
    say("Next: open them, delete what you don't want read, and fix words. "
        f"Lines starting with -- are not read. Then click Make audio.")
    return made


# =====================================================================
# Script -> speech plan
# =====================================================================
def load_pronunciations(folders):
    """'word = how to say it' lines from pronunciations.txt (project folder, then the
    notes folder; the notes folder wins)."""
    pron = {}
    for folder in folders:
        f = Path(folder) / PRONUNCIATION_FILE
        if not f.is_file():
            continue
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            word, spoken = (x.strip() for x in line.split("=", 1))
            if word:
                pron[word] = spoken
    return pron


def apply_pronunciations(text, pron):
    for word in sorted(pron, key=len, reverse=True):
        text = re.sub(r"(?<!\w)" + re.escape(word) + r"(?!\w)",
                      lambda m, s=pron[word]: s, text)
    return text


def script_entries(script_path):
    """[(kind, text), ...] from a script: kind = heading | item | para. Comments dropped."""
    entries = []
    for raw in Path(script_path).read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("--"):
            continue
        if line.startswith("#"):
            entries.append(("heading", line.lstrip("#").strip()))
        elif re.match(r"^[-*•]\s+", line):
            entries.append(("item", re.sub(r"^[-*•]\s+", "", line)))
        else:
            entries.append(("para", line))
    return [(k, t) for k, t in entries if re.search(r"\w", t)]


def note_plan(script_path, numbers=True, lang="en-us", pron=None):
    """[(text, pause_after_seconds), ...] for one script, ready for Kokoro."""
    plan = []
    for kind, text in script_entries(script_path):
        if pron:
            text = apply_pronunciations(text, pron)
        if numbers and lang.startswith("en"):
            text = e2a.spoken_text(text)
        if kind == "heading":
            plan.append((text, e2a.PAUSE_HEADING))
            continue
        end_pause = PAUSE_ITEM if kind == "item" else e2a.PAUSE_PARAGRAPH
        sents = [s for s in e2a.split_sentences(text) if re.search(r"\w", s)]
        for i, s in enumerate(sents):
            plan.append((s, end_pause if i == len(sents) - 1 else e2a.PAUSE_SENTENCE))
    return plan


# =====================================================================
# Speaking, merging
# =====================================================================
def audio_seconds(path):
    path = Path(path)
    if shutil.which("ffprobe"):
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "default=nw=1:nk=1", str(path)],
                             capture_output=True, text=True, creationflags=NO_WINDOW)
        try:
            return float(out.stdout.strip())
        except ValueError:
            pass
    try:
        import soundfile as sf
        return sf.info(str(path)).duration
    except Exception:
        return 0.0


def fmt_minutes(seconds):
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def speak_notes(sources, voice=e2a.DEFAULT_VOICE, speed=e2a.DEFAULT_SPEED, fmt="mp3",
                overwrite=False, numbers=e2a.NUMBERS_TO_WORDS,
                words_per_line=e2a.TTS_WORDS_PER_SUBTITLE, align_model=None):
    """Step 2: audio + word-highlighted .srt for each note. Missing scripts are made first.
    Returns one result per note: title, source, script, audio, srt, seconds."""
    e2a.check_speed(speed)
    sources = collect_notes(sources)
    stems = stems_for(sources)
    kokoro = e2a.load_kokoro()
    e2a.check_voice(kokoro, voice)
    lang = e2a.lang_for(voice)
    results, failed = [], []
    for i, src in enumerate(sources, 1):
        stem = stems[src]
        out = out_dir_for(src)
        script = script_path_for(src, stem)
        audio, srt = out / f"{stem}.{fmt}", out / f"{stem}.srt"
        say(f"[{i}/{len(sources)}] {src.name}")
        try:
            if not script.exists():
                info = make_script(src, script)
                say(f"    script made: {script.name} ({info['words']} words)")
            fresh = (audio.exists() and srt.exists()
                     and audio.stat().st_mtime >= script.stat().st_mtime)
            if fresh and not overwrite:
                say("    already done (script not changed since), skipping")
            else:
                pron = load_pronunciations([e2a.TTS_DIR, src.parent, out])
                plan = note_plan(script, numbers, lang, pron)
                if not plan:
                    raise UserError(f"{script.name} has nothing to read (all lines start with --?).")
                wav = out / f"{stem}.wav"
                e2a.speak_chapter(kokoro, plan, voice, speed, wav, srt, words_per_line,
                                  align_model)
                made = e2a.to_mp3(wav) if fmt == "mp3" else wav
                audio = Path(made)
            seconds = audio_seconds(audio)
            say(f"    {fmt_minutes(seconds)} min -> {audio}")
            entries = script_entries(script)
            title = entries[0][1] if entries and entries[0][0] == "heading" else stem
            results.append({"title": title, "source": src, "script": script,
                            "audio": audio, "srt": srt, "seconds": seconds})
        except UserError:
            raise
        except Exception as e:      # one bad note does not stop the rest
            say(f"    FAILED: {type(e).__name__}: {e}")
            failed.append(src.name)
    if failed:
        raise UserError(f"{len(failed)} note(s) failed: {', '.join(failed)}. "
                        "Run again to retry them; finished notes are skipped.")
    return results


def _parse_srt(text):
    cues = []
    for block in re.split(r"\n\s*\n", text.strip().replace("\r\n", "\n")):
        lines = block.split("\n")
        for j, line in enumerate(lines):
            m = re.match(r"(\d+):(\d+):(\d+),(\d+)\s*-->\s*(\d+):(\d+):(\d+),(\d+)", line.strip())
            if m:
                g = [int(x) for x in m.groups()]
                a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                cues.append((a, b, "\n".join(lines[j + 1:])))
                break
    return cues


def merge_notes(results, out_file=None):
    """Join the notes' audio (and .srt) into one file, in the given order."""
    if len(results) < 2:
        raise UserError("Merging needs at least 2 notes.")
    if not shutil.which("ffmpeg"):
        raise UserError("Merging needs ffmpeg. See the README (What You Need First, step 2).")
    first = Path(results[0]["audio"])
    ext = first.suffix
    if any(Path(r["audio"]).suffix != ext for r in results):
        raise UserError("All notes must have the same audio format to be merged.")
    if out_file is None:
        name = MERGED_NAME.format(date=datetime.date.today().isoformat())
        out_file = first.parent / f"{name}{ext}"
        n = 2
        while out_file.exists():
            out_file = first.parent / f"{name} ({n}){ext}"
            n += 1
    out_file = Path(out_file)
    list_file = out_file.with_suffix(".list.txt")
    list_file.write_text("\n".join("file '{}'".format(
        Path(r["audio"]).resolve().as_posix().replace("'", r"'\''")) for r in results),
        encoding="utf-8")
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                        "-i", str(list_file), "-c", "copy", str(out_file)],
                       check=True, creationflags=NO_WINDOW)
    except subprocess.CalledProcessError:
        raise UserError("ffmpeg could not merge the notes. See the lines above.")
    finally:
        list_file.unlink(missing_ok=True)

    cues, offset = [], 0.0          # the .srt follows the merged audio
    for r in results:
        srt = Path(r["srt"])
        if srt.is_file():
            for a, b, txt in _parse_srt(srt.read_text(encoding="utf-8-sig")):
                cues.append((a + offset, b + offset, txt))
        offset += audio_seconds(r["audio"]) or r["seconds"]
    merged_srt = out_file.with_suffix(".srt")
    merged_srt.write_text("".join(f"{i}\n{e2a.srt_time(a)} --> {e2a.srt_time(b)}\n{t}\n\n"
                                  for i, (a, b, t) in enumerate(cues, 1)), encoding="utf-8")
    seconds = audio_seconds(out_file) or offset
    say(f"Merged {len(results)} notes ({fmt_minutes(seconds)} min) -> {out_file}")
    return {"audio": out_file, "srt": merged_srt, "seconds": seconds}


# =====================================================================
# Email summary
# =====================================================================
_EMAIL = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


def parse_addresses(text):
    addrs = [a.strip() for a in re.split(r"[,;\s]+", text or "") if a.strip()]
    bad = [a for a in addrs if not _EMAIL.match(a)]
    if bad:
        raise UserError(f"Not a valid email address: {', '.join(bad)}")
    return addrs


def load_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(**values):
    data = load_settings()
    data.update({k: v for k, v in values.items() if v is not None})
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def keyring_available():
    try:
        import keyring  # noqa: F401
        return True
    except ImportError:
        return False


def get_password(sender):
    """App password: environment variable first, then the system password store."""
    if os.environ.get(PASSWORD_ENV):
        return os.environ[PASSWORD_ENV]
    if sender and keyring_available():
        import keyring
        try:
            return keyring.get_password(KEYRING_SERVICE, sender)
        except Exception:
            return None
    return None


def remember_password(sender, password):
    """Save the app password in Windows Credential Manager / macOS Keychain."""
    if not keyring_available():
        raise UserError("To remember the password, install keyring: "
                        "python -m pip install -U keyring")
    import keyring
    keyring.set_password(KEYRING_SERVICE, sender, password)


def outline(script_path, max_points=6):
    """Short summary from the script: each heading with its first sentence.
    Without headings: the first sentences of the first paragraphs."""
    entries = [(k, t) for k, t in script_entries(script_path)[1:]      # [0] is the title
               if not t.startswith("A table with")]
    points, i = [], 0
    if any(k == "heading" for k, _ in entries):
        while i < len(entries) and len(points) < max_points:
            kind, text = entries[i]
            if kind == "heading":
                nxt = next((t for k, t in entries[i + 1:] if k != "heading"), "")
                first = e2a.split_sentences(nxt)[0] if nxt else ""
                points.append(f"{text}: {first}" if first else text)
            i += 1
    else:
        for kind, text in entries:
            if len(points) >= min(3, max_points):
                break
            points.append(e2a.split_sentences(text)[0])
    return [p if len(p) <= 160 else p[:157].rsplit(" ", 1)[0] + "..." for p in points]


def build_email(results, to, sender=None, merged=None, attach=False):
    total = sum(r["seconds"] for r in results)
    if len(results) == 1:
        subject = f"Listen again: {results[0]['title']} ({fmt_minutes(total)} min)"
    else:
        subject = f"Listen again: {len(results)} notes ({fmt_minutes(total)} min)"
    lines = ["Your notes are ready to listen to.", ""]
    for n, r in enumerate(results, 1):
        lines.append(f"{n}. {r['title']} ({fmt_minutes(r['seconds'])} min)")
        for p in outline(r["script"]):
            lines.append(f"   - {p}")
        lines += [f"   Audio:    {Path(r['audio']).resolve()}",
                  f"   Original: {Path(r['source']).resolve()}", ""]
    if merged:
        lines += [f"All notes in one file ({fmt_minutes(merged['seconds'])} min):",
                  f"   {Path(merged['audio']).resolve()}", ""]

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender or to[0]
    msg["To"] = ", ".join(to)
    attached, too_big = [], []
    if attach:
        files = [merged["audio"]] if merged else [r["audio"] for r in results]
        budget = ATTACH_LIMIT_MB * 1024 * 1024
        for f in files:
            f = Path(f)
            size = f.stat().st_size
            if size <= budget:
                attached.append(f)
                budget -= size
            else:
                too_big.append(f.name)
        if attached:
            lines.append("Attached: " + ", ".join(f.name for f in attached))
        if too_big:
            lines.append(f"Not attached (over {ATTACH_LIMIT_MB} MB in total): "
                         + ", ".join(too_big))
        lines.append("")
    lines.append("Sent by readalong-studio")
    msg.set_content("\n".join(lines))
    for f in attached:
        subtype = "mpeg" if f.suffix.lower() == ".mp3" else "wav"
        msg.add_attachment(f.read_bytes(), maintype="audio", subtype=subtype, filename=f.name)
    return msg


def send_email(msg, sender, password, host=SMTP_HOST, port=SMTP_PORT):
    try:
        context = ssl.create_default_context()
        if int(port) == 465:
            server = smtplib.SMTP_SSL(host, int(port), timeout=60, context=context)
        else:
            server = smtplib.SMTP(host, int(port), timeout=60)
            server.starttls(context=context)
        with server:
            server.login(sender, password.replace(" ", ""))
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise UserError("The mail server did not accept the sign-in. For Gmail, use an app "
                        "password (16 letters from myaccount.google.com/apppasswords), not "
                        "your normal password. See the README.")
    except (smtplib.SMTPException, OSError, socket.timeout) as e:
        raise UserError(f"Could not send the email through {host}:{port} "
                        f"({type(e).__name__}: {e}). Check the internet connection.")


def email_summary(results, to, sender=None, password=None, merged=None, attach=False,
                  host=SMTP_HOST, port=SMTP_PORT):
    """Send the summary. Without a sender or password, save a draft (.eml) instead."""
    to = parse_addresses(to) if isinstance(to, str) else list(to)
    if not to:
        raise UserError("Enter the email address to send the summary to.")
    msg = build_email(results, to, sender, merged, attach)
    password = password or get_password(sender)
    if sender and password:
        say(f"Sending the summary to {', '.join(to)} (from {sender})")
        send_email(msg, sender, password, host, port)
        say("Email sent.")
        return None
    folder = Path(results[0]["audio"]).parent
    draft = folder / f"email_{datetime.datetime.now():%Y-%m-%d_%H%M}.eml"
    draft.write_bytes(bytes(msg))
    say("Email not sent: no sender email and app password set up.")
    say(f"Draft saved instead: {draft}")
    say("Double-click it to open it in your mail app, then send it.")
    return draft


def send_test_email(to, sender, password=None, host=SMTP_HOST, port=SMTP_PORT):
    to = parse_addresses(to) if isinstance(to, str) else list(to)
    if not to:
        raise UserError("Enter the email address to send to.")
    if not sender:
        raise UserError("Enter the sender email (your Gmail address).")
    parse_addresses(sender)
    password = password or get_password(sender)
    if not password:
        raise UserError("Enter the app password for the sender email.")
    msg = EmailMessage()
    msg["Subject"] = "readalong-studio: test email"
    msg["From"], msg["To"] = sender, ", ".join(to)
    msg.set_content("It works. Summaries of your notes will arrive like this.\n\n"
                    "Sent by readalong-studio")
    say(f"Sending a test email to {', '.join(to)} (from {sender})")
    send_email(msg, sender, password, host, port)
    say("Test email sent. Check the inbox (and the spam folder the first time).")


# =====================================================================
# All steps in one call (used by the window and the terminal)
# =====================================================================
def notes_to_audio(sources, voice=e2a.DEFAULT_VOICE, speed=e2a.DEFAULT_SPEED, fmt="mp3",
                   overwrite=False, numbers=e2a.NUMBERS_TO_WORDS,
                   words_per_line=e2a.TTS_WORDS_PER_SUBTITLE, align_model=None,
                   merge=False, email_to=None, sender=None, password=None, attach=False):
    results = speak_notes(sources, voice, speed, fmt, overwrite, numbers, words_per_line,
                          align_model)
    merged = None
    if merge:
        if len(results) >= 2:
            merged = merge_notes(results)
        else:
            say("Only one note: nothing to merge.")
    if email_to:
        email_summary(results, email_to, sender, password, merged, attach)
    say(f"\nAudio and .srt files are in: {Path(results[0]['audio']).parent}")
    return results, merged


# =====================================================================
# Command line
# =====================================================================
def main():
    ap = argparse.ArgumentParser(description="Notes (.docx, .pdf, .txt, .md) to audio "
                                 "with Kokoro TTS.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("script", help="make the editable scripts (step 1)")
    p.add_argument("notes", nargs="+", help="note files or folders")
    p.add_argument("--redo", action="store_true", help="replace existing scripts")

    p = sub.add_parser("speak", help="make audio + .srt (step 2)")
    p.add_argument("notes", nargs="+", help="note files or folders")
    p.add_argument("--voice", default=e2a.DEFAULT_VOICE)
    p.add_argument("--speed", type=float, default=e2a.DEFAULT_SPEED)
    p.add_argument("--wav", action="store_true", help="keep WAV instead of MP3")
    p.add_argument("--redo", action="store_true", help="make finished notes again")
    p.add_argument("--merge", action="store_true", help="also join all notes into one file")
    p.add_argument("--email", metavar="TO", help="send a summary to this address")
    p.add_argument("--sender", help="send from this address (default: saved setting)")
    p.add_argument("--attach", action="store_true", help="attach the audio to the email")

    p = sub.add_parser("test-email", help="check the email setup")
    p.add_argument("to")
    p.add_argument("--sender", help="send from this address (default: saved setting)")

    a = ap.parse_args()
    try:
        if a.cmd == "script":
            make_scripts(a.notes, a.redo)
        elif a.cmd == "speak":
            sender = a.sender or load_settings().get("sender")
            notes_to_audio(a.notes, a.voice, a.speed, "wav" if a.wav else "mp3", a.redo,
                           merge=a.merge, email_to=a.email, sender=sender, attach=a.attach)
        else:
            send_test_email(a.to, a.sender or load_settings().get("sender"))
    except UserError as e:
        raise SystemExit(f"ERROR: {e}")
    except KeyboardInterrupt:
        raise SystemExit("\nStopped.")


if __name__ == "__main__":
    main()
