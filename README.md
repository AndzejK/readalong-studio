# readalong-studio

Turn audio, video and books into listen-and-repeat practice: transcripts with word-by-word highlighting, chapter cutting, file merging, splitting audiobooks into chapters, turning EPUB books into audiobooks, and listening to your own notes.

The app (`Transcript-generator-widget.py`) opens a window with six tabs. It works on **macOS** and **Windows**.

| Tab | What it does | What you get |
|---|---|---|
| **1. Transcribe**, *Transcript only* | Writes down what is said. No video is made, so it is much faster. Works for audio and video. | `<name>.txt` and `<name>.srt` |
| **1. Transcribe**, *Transcript video* | Audio: makes a video with a scrolling transcript, with the current word highlighted for listening and repeating. Video: writes colored subtitles. | Audio → `<name>_transcript.mp4`. Video → `<name>.srt` and `<name>_color.srt` |
| **1. Transcribe**, *Video from existing .srt* | Makes the scrolling transcript video from audio + its `.srt`. No transcribing. | `<name>_transcript.mp4` |
| **1. Transcribe**, *Plain MP4* | Converts audio to an MP4 with a black screen and no text. No transcribing. | `<name>_video.mp4` |
| **2. Cut chapters** | Cuts the chapters you choose and joins them in your order, such as `4,14,7`. | `<name>_chapters_4_14_7.mp4` (or `.mp3`) |
| **3. Merge files** | Joins several files (chunks) into one, in the order you set. | `<first file>_merged.mp4` (or `.mp3`) |
| **4. Split audiobook** | Splits an audiobook into chapters, then transcribes each chapter with Whisper. Uses the chapter list stored in the file (`.m4b`). No list inside (most `.mp3` files)? **Find chapters** finds them for you. | A `<name>_chapters` folder with an `.mp3`, `.srt` and `.txt` for each chapter |
| **5. EPUB to audio** | Reads an EPUB book aloud with Kokoro TTS, offline, one chapter at a time. | A `<book>_text\_audio` folder with an `.mp3` and `.srt` for each chapter |
| **6. Notes to audio** | Reads your notes (Word, PDF, `.txt`, `.md`) aloud with Kokoro, word for word. Tables are read row by row. Optional: merge them into one file and email yourself a summary. | A `_notes_audio` folder next to your notes with a script `.txt`, `.mp3` and `.srt` for each note |

All `.srt` files use the same style: the current word is underlined (`<u>word</u>`), so you can read along in your own player, karaoke style.

Where the steps differ, you will see a **macOS** and a **Windows** version. The Windows commands are for **PowerShell**.

## Contents

- [Project Files](#project-files)
- [Where Files Go](#where-files-go)
- [What You Need First (one time only)](#what-you-need-first-one-time-only)
- [How to Start](#how-to-start)
- [Tab 1: Transcribe](#tab-1-transcribe)
- [Tab 2: Cut chapters](#tab-2-cut-chapters)
- [Tab 3: Merge files](#tab-3-merge-files)
- [Tab 4: Split audiobook](#tab-4-split-audiobook)
- [Tab 5: EPUB to audio](#tab-5-epub-to-audio)
- [Tab 6: Notes to audio](#tab-6-notes-to-audio)
- [Terminal Version (no window)](#terminal-version-no-window)
- [Changing Default Settings](#changing-default-settings)
- [Troubleshooting](#troubleshooting)

---

## Project Files

```
readalong-studio/
├── Transcript-generator-widget.py   <- the app: run this to open the window
├── epub_to_audio.py                 <- the EPUB engine (Tab 5) + its own terminal commands
├── notes_to_audio.py                <- the notes engine (Tab 6) + its own terminal commands
├── chapter_finder.py                <- Find chapters (Tab 4) + its own terminal command
├── pronunciations.txt               <- optional: how to say your own words (Tab 6)
├── models/                          <- Kokoro files for Tab 5 (download once, not in Git)
│   ├── kokoro-v1.0.onnx
│   └── voices-v1.0.bin
├── requirements.txt                 <- the Python packages
├── .gitignore
└── README.md
```

**Keep `Transcript-generator-widget.py`, `epub_to_audio.py`, `notes_to_audio.py` and `chapter_finder.py` in the same folder.** The window imports `epub_to_audio.py` for Tab 5 and `notes_to_audio.py` for Tab 6, and Tab 6 uses the voice engine in `epub_to_audio.py`. If one of them is missing, the other tabs still work, and the affected tab shows a message instead. Tab 4 uses `chapter_finder.py` for **Find chapters**. If it is missing, only that button shows a message.

`epub_to_audio.py`, `notes_to_audio.py` and `chapter_finder.py` also work on their own in the terminal (see [Terminal Version](#terminal-version-no-window)).

> **Related repositories:** this app combines [shadow-studio](https://github.com/AndzejK/shadow-studio) (Tabs 1–4) and [epub-to-audio](https://github.com/AndzejK/epub-to-audio) (Tab 5) in one window. Those repositories still exist on their own, but new changes are made here.

### Get the project

```powershell
cd $HOME\Documents\edu
git clone https://github.com/AndzejK/readalong-studio.git
cd readalong-studio
```

Then follow [What You Need First](#what-you-need-first-one-time-only). The Kokoro files in `models\` are not in Git, so download them once on each computer.

---

## Where Files Go

| File | Where |
|---|---|
| `Transcript-generator-widget.py`, `epub_to_audio.py`, `notes_to_audio.py` | Anywhere, **in the same folder**. You `cd` into this folder to run them. |
| `kokoro-v1.0.onnx`, `voices-v1.0.bin` | In a **`models` folder** next to the scripts, or directly next to them. Needed only for Tabs 5 and 6. |
| Your audio, video, `.m4b` or `.epub` files | Anywhere. You pick them in the window. |
| `chapters.txt` | **Next to your media file.** The **Cut chapters** tab loads it from there and saves it there for you. **Find chapters** (Tab 4) saves it there too, and keeps the previous one as `chapters_old.txt`. |
| Parts of a very long file (Tab 1) | **In a new subfolder next to the file**, named after it and ending with `_parts`. For example, `My Book.mp3` → `My Book_parts\`. See [Very long files](#very-long-files). |
| Split audiobook files (Tab 4) | **In a new subfolder next to your audiobook**, named after it and ending with `_chapters`. For example, `My Book.m4b` → `My Book_chapters\`. |
| EPUB to audio files (Tab 5) | **In a new subfolder next to your book**, named after it and ending with `_text`. The chapter text goes there, and the audio goes into `_audio` inside it. For example, `My Book.epub` → `My Book_text\_audio\`. |
| Notes to audio files (Tab 6) | **In a `_notes_audio` subfolder next to your notes.** For example, `Notes\Books to read.docx` → `Notes\_notes_audio\Books to read.mp3`. |
| `pronunciations.txt` (Tab 6) | In the **project folder** (all notes), or **next to your notes** (only those notes). |
| Email settings (Tab 6) | `To` and `From` are saved in `.readalong-studio\email.json` in your user folder. The app password is **never** saved there. |
| New files (Tabs 1–3) | **Next to your original file.** For a merge, next to the **first** file in the list. Existing files are never overwritten: a number is added instead, for example `talk_merged (2).mp3`. |
| The Python environment (venv) | **In its own folder**, outside the project: `$HOME\venvs\readalong-env` (Windows) or `~/venvs/readalong-env` (macOS). It never ends up in Git. |

---

## What You Need First (one time only)

### Pre-check: what do you already have?

Run these checks first. If an item is already there, skip its step below.

**Windows (PowerShell)**
```powershell
py --list                       # 1. Python: look for 3.12 (3.10-3.13 also work)
py -3.12 -m tkinter             # 1. Window support: a small test window should open
ffmpeg -version                 # 2. ffmpeg
ffprobe -version                # 2. ffprobe
Test-Path $HOME\venvs\readalong-env                     # 3. venv exists? (True/False)
& $HOME\venvs\readalong-env\Scripts\python.exe -m pip show openai-whisper pillow kokoro-onnx soundfile python-docx pdfplumber   # 3. packages installed?
Get-ChildItem $HOME\Documents\edu\readalong-studio\models   # 4. Kokoro voice files
```

**macOS**
```bash
python3.12 --version            # 1. Python
python3.12 -m tkinter           # 1. Window support: a small test window should open
ffmpeg -version                 # 2. ffmpeg
ffprobe -version                # 2. ffprobe
ls ~/venvs/readalong-env        # 3. venv exists?
~/venvs/readalong-env/bin/python -m pip show openai-whisper pillow kokoro-onnx soundfile python-docx pdfplumber   # 3. packages installed?
ls -lh ~/Documents/edu/readalong-studio/models          # 4. Kokoro voice files
```

| Check | Ready if you see | If not |
|---|---|---|
| Python | `3.12` in the list, or `Python 3.12.x` | Do step 1. Only `3.14` or newer? Install 3.12 too. You can keep both. |
| Window support | A small test window opens | Do step 1 (see the tkinter note there). |
| ffmpeg / ffprobe | A version number for both | Do step 2. |
| venv | `True` (Windows) or a list of folders (macOS) | Do step 3. |
| Packages | Details for all 6 packages | `Package(s) not found`: turn on the venv and run only the `pip install` line from step 3. Packages are installed per venv (see the note below). |
| Voice files | `kokoro-v1.0.onnx` and `voices-v1.0.bin`, over 300 MB together | Do step 4. A file of only a few KB means the download failed. Download it again. |

> **Note:** Packages are installed **per venv**. A package installed in one venv is not visible in another venv, or in your main Python. If the packages are missing, install them into the venv you will use for this project.

> **Everything ready?** Go straight to **[How to Start](#how-to-start)**.

---

### 1. Python 3.12

Use Python **3.12**. Kokoro (Tab 5) works only with Python **3.10 to 3.13**, and Whisper works with these versions too. Newer versions, such as 3.14, will not work for Tab 5.

- **macOS:** `brew install python@3.12 python-tk@3.12` (Python with window support)
- **Windows:** `winget install --id Python.Python.3.12 -e`
  If you use the python.org installer, tick **"Add python.exe to PATH"**. Window support (tkinter) is included. Close and reopen PowerShell, then check with `py -3.12 --version`.

### 2. ffmpeg (includes ffprobe)

- **macOS:** `brew install ffmpeg`
- **Windows:** `winget install --id Gyan.FFmpeg -e`, then close and reopen PowerShell.

Check with `ffmpeg -version` and `ffprobe -version`.

Tabs 1 to 4 need ffmpeg. Tab 5 works without it, but then makes `.wav` files instead of `.mp3`.

### 3. A virtual environment (venv) with the Python packages

One venv holds everything: Whisper for Tabs 1, 4 and 5, Kokoro for Tabs 5 and 6, and python-docx and pdfplumber for reading Word and PDF notes in Tab 6. It is kept in its own `venvs` folder, separate from the project.

**Windows**
```powershell
mkdir $HOME\venvs                                # folder for all your venvs (once)
py -3.12 -m venv $HOME\venvs\readalong-env          # create the venv
& $HOME\venvs\readalong-env\Scripts\Activate.ps1    # turn it on
python --version                                 # should print 3.12.x
python -m pip install -U pip
python -m pip install -U openai-whisper pillow kokoro-onnx soundfile python-docx pdfplumber
deactivate
```

**macOS**
```bash
mkdir -p ~/venvs
python3.12 -m venv ~/venvs/readalong-env
source ~/venvs/readalong-env/bin/activate
python --version                                 # should print 3.12.x
python -m pip install -U pip
python -m pip install -U openai-whisper pillow kokoro-onnx soundfile python-docx pdfplumber
deactivate
```

Instead of the last `pip install` line, you can also run `python -m pip install -U -r requirements.txt` from the project folder.

Optional: `python -m pip install -U keyring` lets Tab 6 remember your email app password on this PC (Windows Credential Manager, macOS Keychain).

> **Windows:** if PowerShell says *"running scripts is disabled on this system"*, run this once and try again:
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

> **Already have a venv from shadow-studio (`whisper-env` or `shadow-env`)?** You can keep using it if `python --version` shows 3.10 to 3.13. Turn it on and run `python -m pip install -U kokoro-onnx soundfile python-docx pdfplumber`. If it shows a newer version, create `readalong-env` as shown above.

### 4. Kokoro voice files (only for Tabs 5 and 6)

Go to the project folder, create the `models` folder, then download both files into it.

**Windows** (type `curl.exe`, not `curl`. In PowerShell, `curl` is a different command.)
```powershell
cd $HOME\Documents\edu\readalong-studio
mkdir models
curl.exe -L -o models\kokoro-v1.0.onnx https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx
curl.exe -L -o models\voices-v1.0.bin https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
```

**macOS**
```bash
cd ~/Documents/edu/readalong-studio
mkdir -p models
curl -L -o models/kokoro-v1.0.onnx https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx
curl -L -o models/voices-v1.0.bin https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
```

If the links fail, download both files from the kokoro-onnx GitHub releases page.

The files are large (over 300 MB together). `.gitignore` keeps them out of Git.

---

## How to Start

1. Open **PowerShell** (Windows) or **Terminal** (macOS).
2. Turn on the venv:
   - Windows: `& $HOME\venvs\readalong-env\Scripts\Activate.ps1`
   - macOS: `source ~/venvs/readalong-env/bin/activate`

   You should see `(readalong-env)` at the start of the line.
3. Go to the project folder, for example:
   - Windows: `cd $HOME\Documents\edu\readalong-studio`
   - macOS: `cd ~/Documents/edu/readalong-studio`
4. Start it:
   ```
   python Transcript-generator-widget.py
   ```
   A window opens. Keep the terminal open while you use it.

The **log** at the bottom of the window shows each step. When a job finishes, you see `All finished.` If something is wrong, a message box tells you what to fix. The window stays open, so you can fix it and try again.

Only one job runs at a time. While a job runs, the start buttons are greyed out. If you close the window during a job, it asks first, because the job stops.

> **Tip (Windows):** to turn on the venv with one word, run `notepad $PROFILE` and add this line:
> `function readalong { & $HOME\venvs\readalong-env\Scripts\Activate.ps1 }`
> Save, then reopen PowerShell. Now `readalong` turns it on. If Notepad says the file does not exist, run `New-Item -Path $PROFILE -ItemType File -Force` first.

---

## Tab 1: Transcribe

1. Click **File...** for one file, or **Folder...** for every audio and video file in a folder.
2. Under **Make**, choose what you want:
   - **Transcript only (.txt + .srt):** text files only, for audio and video. No video is made, so it is much faster.
     - `<name>.txt`: plain text, one sentence per line. Good for reading, editing, or copying.
     - `<name>.srt`: the same text with timestamps and the current word underlined. Open it in VLC or your own player with the original file.

     Font size, words per line, scroll time and colors are not used here, so they are greyed out.
   - **Transcript video / colored subtitles:** the original behavior.
     - Audio → `<name>_transcript.mp4` with the scrolling, highlighted transcript.
     - Video → `<name>.srt` and `<name>_color.srt`.

     This option **always transcribes again**, even if an `.srt` already exists. To reuse an `.srt`, choose **Video from existing .srt**.
   - **Video from existing .srt:** makes `<name>_transcript.mp4` from the audio and the `<name>.srt` (or `<name>_color.srt`) next to it. **Nothing is transcribed**, so it is much faster.
     - Use it after **Transcript only**, **Split audiobook**, **EPUB to audio** or **Notes to audio**, or after you fix mistakes in the `.srt`.
     - Word-highlighted `.srt` files give exact word timing. In a plain `.srt`, the time is shared evenly between the words of each subtitle.
     - Model and Language are not used, so they are greyed out. Font size, words per line, scroll time and colors are used.
     - In a folder, audio files without an `.srt` and video files are skipped.
   - **Plain MP4 (black screen, no text):** converts audio to `<name>_video.mp4`. Use it when a player or app only accepts video files. **Nothing is transcribed.**
     - MP3, M4A and AAC sound is copied as it is: no quality loss, and a long audiobook takes only seconds to a minute.
     - WAV, FLAC and OGG sound is converted to AAC, which is slower.
     - All settings except the file are greyed out. Video files are skipped.
     - Tip: add the `.srt` in your player to get subtitles on the black screen.
3. Choose the settings (optional):
   - **Model:** `tiny` and `base` are fast, `small` is a good balance, and `medium` and `large` are more accurate but slower.
   - **Language:** `en` for English.
   - **Font size**, **Words per line**, **Scroll time**: how the transcript video looks. The space between lines is set to 1.5 × the font size.
   - **Current word / Spoken words / Not spoken yet:** click to pick a color. The current-word color is also used in `_color.srt`.
4. Click **Start**.

The first run downloads the Whisper model, which can take a few minutes. The two options that do not transcribe do not need it.

| Make | Whisper? | Speed |
|---|---|---|
| Transcript only | Yes | Medium (no video is drawn) |
| Transcript video / colored subtitles | Yes, every time | Slowest |
| Video from existing .srt | No | Medium (only the video is drawn) |
| Plain MP4 | No | Fastest |

> **Tip:** To set the default choice, change `OUTPUT_MODE` at the top of the script: `"text"`, `"video"`, `"srt"` or `"plain"`.

### Very long files

Whisper loads the whole file into memory before it starts. A very long file, such as a 14-hour audiobook in one `.mp3`, can stop with `MemoryError: Unable to allocate ...`. A smaller **Model** does not fix this, because the problem is the length of the file.

When this happens, a **File too long** window asks how many equal parts to cut the file into:

- **2** = two halves, **3** = three thirds, and so on. The suggested number gives parts of about 2 hours.
- The parts are cut without re-encoding (fast, no quality loss) into a new subfolder next to the file. Then each part is transcribed:

  ```
  Audiobooks\
  ├── My Book.mp3                    <- your file (not changed)
  └── My Book_parts\                 <- new subfolder
      ├── My Book - part 1 of 7.mp3
      ├── My Book - part 1 of 7.txt
      ├── My Book - part 1 of 7.srt
      └── ...
  ```

- If a part is still too long, you are asked again for that part.
- **Cancel** stops the job.

Good to know:
- Parts are cut **by time**, not by sentence, so a word at the start or end of a part can be cut in half.
- Each part's `.srt` starts at `0:00`, so it matches its own part.
- Parts that already exist are kept, so a stopped job can continue.
- It works with **Transcript only**, and with audio in **Transcript video**. Videos in **Transcript video** mode are transcribed by a separate Whisper program, so they show a normal error instead. Cut them first in **Tab 2**.
- If the audiobook has a chapter list inside (`.m4b`), **Tab 4: Split audiobook** is better: it cuts at the real chapters. No chapter list? Keep the `.srt` files of the parts: **Find chapters** in Tab 4 uses them to find the chapters.

---

## Tab 2: Cut chapters

1. Click **Browse...** and pick **one** media file.
   If a `chapters.txt` is next to it, it is loaded into the box. If not, a sample is shown.
2. Edit the chapter list in the box. Use one line per chapter, `number, start, end`:
   ```
   # number, start, end
   4,  00:24:30, 00:34:54
   7,  00:54:34, 01:01:19.500
   14, 01:50:52, 01:57:52
   ```
   - Times can be `hh:mm:ss`, `mm:ss`, or seconds such as `750`.
   - **Milliseconds:** put a **dot** before them: `01:01:20.250`. Do not use a colon (`01:01:20:000`) or a comma (`01:01:20,000`).
   - Lines starting with `#` are ignored. Text after `#` on a line is ignored too.
3. In **Chapters to keep, in order**, type something like `4,14,7`.
4. Click **Save chapters and cut**. The list is saved as `chapters.txt` next to your media file, and the cut starts.

Mistakes in the list, such as a bad time, a missing comma, or an end time before the start, are shown with the line number **before** anything is cut.

> **Tip:** Tab 4 saves the chapter list of an `.m4b` as `chapters.txt`, so you can cut and join chapters of an audiobook here without typing the times.

---

## Tab 3: Merge files

Use this to join chunks into one file, for example parts you cut earlier or a recording split into pieces.

1. Click **Add files...** and select the files. You can add more in several steps.
2. Set the order. Files are joined **from top to bottom**.
   - Select a file and click **Up** / **Down**. You can select several with Ctrl or Shift.
   - **Sort by name** puts `part 2` before `part 10`.
   - **Remove** / **Clear** take files off the list. Your files are not deleted.
3. Click **Merge**.

How it joins:
- **Same format** (for example, chunks from the same recording or camera): fast join with no quality loss. It usually takes only seconds.
- **Different formats** (different size, frame rate or codec): everything is converted to match the **first** file's picture size, then joined. This is slower. Pictures with a different shape get black bars instead of being stretched.

Rules:
- Merge **only audio** or **only video**. Do not mix them.
- For a converted video merge, every video needs sound.

---

## Tab 4: Split audiobook

Use this for audiobooks, so you can read along with each chapter in your own player, karaoke style.

An `.m4b` file usually has a **chapter list** inside (chapter titles with start and end times). This tab uses that list, so the chapters match the book exactly. `.m4a` and `.mp3` files with a chapter list work too. No list inside? See [Books without a chapter list](#books-without-a-chapter-list-find-chapters).

1. Click **Browse...** and pick the audiobook.
   The table shows the chapters: number, title, start, length, and **Found by** (where the chapter start came from).
2. Select the chapters to make. You can select several with Ctrl or Shift. **If nothing is selected, all chapters are made.**
3. Choose the settings (optional):
   - **Transcribe each chapter (.srt + .txt):** untick it to get only the `.mp3` files.
   - **Model** and **Language:** the same as in Tab 1.
   - **Redo finished chapters:** when unticked, chapters that are already done are skipped.
4. Click **Split into chapters**. Click **Open folder** to see the results.

### Books without a chapter list (Find chapters)

Most `.mp3` audiobooks have no chapter list inside. **Find chapters** finds the chapter starts for you and saves them as `chapters.txt` next to the book:

1. **Pauses:** it listens for the quiet parts of the book. This is fast and needs no AI: a few minutes for a long book.
2. **Transcript:** if the book has a transcript, it looks for the narrator's chapter announcements, such as *Chapter Two*, *Part 3* or *Prologue*. The words after them become the title, for example *Chapter 2. Caffeine, jet lag and melatonin*.
3. Each chapter start is moved back to the pause just before the announcement, so no word is cut in half.

No transcript, or no announcements in it? Then the **longest pauses** are used instead (pauses of 3 seconds or more, with chapters at least 5 minutes long). This is less exact, and the chapters are named *Chapter 1*, *Chapter 2* and so on.

Steps:

1. Pick the book. The message says it has no chapter list inside.
2. Optional, but much better: make a transcript first. Either:
   - use **Tab 1 → Transcript only** on the book (a long book is cut into parts; that is fine, the parts' `.srt` files are used), or
   - tick **No transcript yet? Transcribe the book first (slow)**. It uses the **Model** box. `tiny` or `base` is enough to hear "Chapter Two".
3. Optional: **Chapters expected:** the number of chapters, for example from the table of contents. It is used only when there is no transcript: the book is then cut at the longest pauses until it has this many chapters. `0` = find out.
4. Click **Find chapters**. The table fills in. **Found by** shows how each start was found:

   | Found by | Meaning |
   |---|---|
   | transcript + pause | Announcement heard, start moved into the pause before it. Most exact. |
   | transcript | Announcement heard, but no pause before it. Starts just before the first word. |
   | pause 4.2 s | No transcript: a pause of 4.2 seconds. Check these. |
   | start of the book | The first chapter always starts at `0:00`. |

5. **Check a few chapters:** select one and click **Listen to start**. A 25-second clip plays, starting 5 seconds before the chapter, so you hear the end of the last chapter and the start of the new one.
6. **Fix mistakes:** click **Edit chapters.txt**, change, add or delete lines, save, then click **Reload**.
   Each line is `number, start, end   # title   [found by]`. The title is used for the file names.
7. Click **Split into chapters**.

Good to know:
#### Example: fixing a wrong break

*Thinking in Bets* by Annie Duke has an introduction and 6 chapters, but Find chapters (pauses only) found 8. Line 4 had the shortest pause (3.0 s), and **Listen to start** showed that it began in the middle of a sentence. So it was a pause inside Chapter 2, not a new chapter.

Before:

```
3, 01:04:02.686, 01:15:52.880 # Chapter 2 - Wanna Bet [pause 3.7 s]
4, 01:15:52.880, 02:09:59.419 # Chapter 4 [pause 3.0 s]
5, 02:09:59.419, 03:27:28.137 # Chapter 3 - Bet to Learn [pause 3.8 s]
```

After:

```
3, 01:04:02.686, 02:09:59.419 # Chapter 2 - Wanna Bet [pause 3.7 s]
4, 02:09:59.419, 03:27:28.137 # Chapter 3 - Bet to Learn [pause 3.8 s]
```

To remove a wrong break:
1. Delete its line.
2. Give the line above it the deleted line's **end** time, so there is no gap.
3. Renumber the lines below it (5 → 4, 6 → 5 ...).
4. Type the real titles after `#`. They become the file names.
5. Save, click **Reload**, and check the table.

Tip: the break with the shortest pause is the most likely to be wrong. Check it first.
- Found chapters are **suggestions**. Pauses inside a chapter (scene breaks, music) or chapters without an announcement can give wrong or missing starts.
- Words like "chapter two" in the middle of a sentence are ignored: an announcement must start a sentence or come after a pause.
- If the first chapter starts more than 20 seconds into the book, the part before it becomes its own chapter, **Opening** (credits).
- Clicking **Find chapters** again replaces `chapters.txt`. The previous one is kept as `chapters_old.txt`.
- A book that already has a chapter list inside does not need it: Find chapters tells you so.

### Where the files are saved

The files are saved **in the same folder as your audiobook**, in a **new subfolder** with the audiobook's name plus `_chapters`. Each chapter gets **3 files** with the same name:

```
Audiobooks\
├── My Book.m4b                      <- your audiobook (not changed)
├── chapters.txt                     <- the chapter list, saved for Tab 2
└── My Book_chapters\                <- new subfolder
    ├── 01_Opening_Credits.mp3
    ├── 01_Opening_Credits.srt
    ├── 01_Opening_Credits.txt
    ├── 02_Chapter_1_The_Road.mp3
    ├── 02_Chapter_1_The_Road.srt
    ├── 02_Chapter_1_The_Road.txt
    └── ...
```

| File | What it is |
|---|---|
| `.mp3` | The chapter audio: mono, 64 kbps (clear for speech, small files). The chapter title, book name and track number (for example `2/24`) are saved in the file's tags. |
| `.srt` | Subtitles with the current word underlined (`<u>word</u>`), for reading along. Times start at `0:00`, so they match the chapter `.mp3`. |
| `.txt` | Plain text, one sentence per line. |

File names start with the chapter number (`01_`, `02_` ...), so they stay in the right order. Characters that are not allowed in file names, such as `:` or `?`, are removed.

### Good to know

- **Stop and continue:** finished `.mp3` and `.srt` files are skipped. If you close the app or a chapter fails, run it again and it continues where it stopped.
- **chapters.txt:** the chapter list from the file is also saved as `chapters.txt` next to the audiobook, so you can use it in **Tab 2: Cut chapters**. An existing `chapters.txt` is never overwritten.
- **No chapter list in the file?** Click **Find chapters** (see [Books without a chapter list](#books-without-a-chapter-list-find-chapters)), or write `chapters.txt` yourself (see Tab 2 for the format).
- **One audiobook per folder** is best, because `chapters.txt` belongs to one book.
- **Whisper takes time:** each chapter is transcribed separately. Try one chapter first and check its `.srt` in your player before you run the whole book.
- **DRM:** protected files, such as Audible downloads, cannot be read.

---

## Tab 5: EPUB to audio

Use this to turn an EPUB book into an audiobook with read-along subtitles. A Kokoro voice reads the book, offline, on your own computer. This tab uses `epub_to_audio.py`, which must be in the same folder as the app.

### Step 1: Extract the chapters

1. Next to **1. EPUB book**, click **Browse...** and pick the `.epub`.
2. Click **Extract chapters**.

This creates a folder next to the book, named after it plus `_text`, with one `.txt` file per chapter, for example `05_Chapter_1.txt`. The **Chapter folder** box and the chapter list are filled in for you.

- **Skipped sections:** cover, contents, copyright, index, and sections with fewer than 80 words (title pages and similar) are skipped. The log lists them.
- **Your edits are kept:** if the book was extracted before, its chapters are just loaded again. Extract never overwrites edited chapter files. To start fresh, delete the `_text` folder.

### Step 2: Check the text (recommended)

Click **Open folder** and open the `.txt` files in any text editor. Delete anything you don't want read aloud, such as notes or a dedication.

- **Line 1** is the chapter title. Then there is **one paragraph per line**.
- To skip a whole chapter, delete its `.txt` file, or just don't select it.
- **Keep the number at the start of the file name** (`05_`) when you rename a file, so the chapters stay in order.

If you already extracted a book earlier (also with the terminal version), click **Browse...** next to **2. Chapter folder** and pick that `_text` folder.

### Step 3: Choose the settings

- **Chapters:** select the chapters to make in the list. You can select several with Ctrl or Shift. **If nothing is selected, all chapters are made.**
- **Voice:** pick from the list or type any Kokoro voice name. See [Recommended voices](#recommended-voices).
- **Speed:** 1.0 is normal, from 0.5 to 2.0. 0.85 to 0.9 is good for listen-and-repeat. The pauses get longer at lower speeds too.
- **Words per subtitle:** `0` shows the whole sentence in each cue, which works best in reader apps. `6` matches the style of Tab 1.
- **Format:** `mp3` (needs ffmpeg) or `wav`. Without ffmpeg, you get `.wav` files anyway.
- **Numbers as words:** keep this on. See [Why numbers are turned into words](#why-numbers-are-turned-into-words).
- **Exact timing with Whisper:** see [How the subtitle timing works](#how-the-subtitle-timing-works). `base` is enough.
- **Redo finished chapters:** when unticked, chapters that already have both audio and `.srt` are skipped.
- **Figure captions:** what to do with lines such as `Figure 1: ...` or `Table 4`: **Read as is** (default), **Announce** (a pause before and after), or **Skip**. See [Figure and table captions](#figure-and-table-captions).

### Step 4: Try a sample

Click **Play a sample**. It reads about 600 characters of the **first selected chapter** (or the first chapter, if none is selected) and opens it in your audio player. Try a few voices and speeds before you make the whole book. Samples are saved in `<book>_text\_samples`.

The sample uses your **Figure captions** choice too.

### Step 5: Make the audiobook

Click **Make audiobook**. The log shows the progress for each chapter. The first run loads the Kokoro model, which takes a few seconds.

### Where the files are saved

```
Books\
├── My Book.epub                   <- your book (not changed)
└── My Book_text\                  <- new subfolder: chapter text (you can edit it)
    ├── 01_Prologue.txt
    ├── 02_Chapter_1.txt
    ├── ...
    ├── _samples\                  <- voice samples
    │   └── sample_bm_lewis_1.0.mp3
    └── _audio\                    <- the audiobook
        ├── 01_Prologue.mp3
        ├── 01_Prologue.srt
        ├── 02_Chapter_1.mp3
        ├── 02_Chapter_1.srt
        └── ...
```

| File | What it is |
|---|---|
| `.mp3` | The chapter audio: mono, 64 kbps. |
| `.srt` | Subtitles with one cue per word and the current word underlined (`<u>word</u>`). Times start at `0:00` and match the chapter `.mp3`. |

There is no extra `.txt` here: the chapter `.txt` files in the `_text` folder are the text.

### Why numbers are turned into words

A written `1984` is only 4 characters, but the voice says *nineteen eighty-four*. If the `.srt` keeps the digits, the highlight runs ahead of the voice. With **Numbers as words** on, the speech and the `.srt` both use the words:

| In the book | Spoken and shown as |
|---|---|
| `1984` / `1990s` | nineteen eighty-four / nineteen nineties |
| `1905` / `2003` | nineteen oh five / two thousand and three |
| `$1,200.50` / `£3.20` | one thousand two hundred dollars and fifty cents / three pounds and twenty pence |
| `$5 million` | five million dollars |
| `45%` / `2.5` | forty-five percent / two point five |
| `21st` | twenty-first |
| `10:30` | ten thirty |
| `1914–1918` / `pages 10-20` | nineteen fourteen to nineteen eighteen / pages ten to twenty |
| `Chapter IV` | Chapter four |
| `007` | zero zero seven |

Good to know:
- This happens only when the audio is made. **Your `.txt` files are not changed.**
- It is used only with **English voices** (`a…` and `b…`).
- Words that mix letters and digits, such as `MP3` or `3D`, are left as they are.
- If a number is read the wrong way, write it as words in the `.txt` file yourself.

### Figure and table captions

Pictures, charts and tables are not read, but their caption is often kept as a line of text, for example:

```
Figure 1: Typical Twenty-Four-Hour Circadian Rhythm (Core Body Temperature)
```

Read in the middle of a chapter, it can sound out of place. Choose what to do with it in **Figure captions**:

| Choice | What you hear | In the `.srt` |
|---|---|---|
| **Read as is** (default) | Read like any other line | Yes |
| **Announce** | Read with a longer pause before and after, so it stands apart | Yes |
| **Skip** | Not read | No |

What counts as a caption:
- A line that starts with *Figure*, *Fig.*, *Table*, *Chart*, *Graph*, *Diagram*, *Illustration*, *Plate*, *Exhibit* or *Map*, followed by a number. For example `Figure 1:`, `Fig. 3.`, `Table 4`, `Figure 1.2 -` or `Chart IV:`.
- After the number, there must be the end of the line or a `:` `.` `-` `–` `—` mark. So a sentence such as "Figure 2 shows how..." is **read normally**.
- Lines longer than 200 characters are never treated as captions.

Good to know:
- The log shows how many captions each chapter has, for example `1 figure/table caption(s): skipped`.
- **Your `.txt` files are not changed.** To remove only some captions, delete those lines in the `.txt` file instead.
- Many books describe the figure in the text around it, so **Skip** usually loses nothing.
- Chapters that are already done are skipped. To hear the new choice in them, tick **Redo finished chapters**.

### How the subtitle timing works

Kokoro makes the audio **one sentence at a time**, so the start and end of each sentence in the `.srt` are exact. Inside a sentence, the time is shared between the words by their **syllables**, and a comma gets a little extra time for the short pause. Each subtitle stays on screen during the pause after it.

This is close, but not perfect. For exact timing, tick **Exact timing with Whisper**: after each chapter is spoken, Whisper listens to it and uses its word times. If Whisper hears a different number of words in a sentence, that sentence keeps the syllable timing. It is slower, and the first time it downloads the chosen Whisper model.

### Recommended voices

The first letter is the accent and the second is the gender: `a` = American, `b` = British, `f` = female, `m` = male.

| Voice | Accent | Notes |
|---|---|---|
| `bm_lewis` | British, male | Default |
| `bm_george` | British, male | Calm, a good alternative |
| `bm_daniel` | British, male | |
| `bm_fable` | British, male | Often listed as the best British male voice |
| `bf_emma` | British, female | Often listed as the best British female voice |
| `am_michael` | American, male | |
| `am_fenrir` | American, male | Often listed as the best American male voice |
| `af_heart` | American, female | Highest-rated Kokoro voice overall |
| `af_bella` | American, female | High quality |

Tips:
- **Match the accent to your goal.** For British English, use a `b…` voice. For American English, use an `a…` voice. The pronunciation is set from the first letter of the voice name.
- **Compare by listening:** use **Play a sample** with the same chapter in a few voices.
- If you type a voice that does not exist, the message lists all available voices.
- **Other languages** (Spanish, French, Japanese and more) are in the same voice file. Type the voice name (see the Kokoro `VOICES.md` list). Numbers are not turned into words for them.

### Good to know

- **Stop and continue:** chapters that are already done are skipped. If a chapter fails, the others still run. Run it again to retry the failed ones.
- **Close the player first:** if a chapter `.mp3` is open in your player, it cannot be replaced.
- **DRM:** protected EPUB books cannot be read.
- **Speed:** making audio is slower than real time on most computers. Start with one chapter.

---

## Tab 6: Notes to audio

Turns your own notes into audio, so you can listen to them instead of reading them again. It reads **Word (`.docx`)**, **PDF**, **`.txt`** and **`.md`** files with the same Kokoro voices as Tab 5, offline. Each note becomes its own `.mp3` with a word-highlighted `.srt`. You can also merge them into one file and email yourself a short summary.

The text is read **word for word**. Your notes are already short, and you wrote them for yourself, so hearing your own words helps you remember them. The **email** has the short summary.

Google Docs: use **File → Download → Microsoft Word (.docx)**.

### Step 1: Add your notes

Click **Add files...** or **Add folder...**. A folder adds every `.docx`, `.pdf`, `.txt` and `.md` file in it (not in subfolders). Word's temporary `~$` files and `pronunciations.txt` are skipped.

### Step 2: Make the scripts and check them (recommended)

Click **Make scripts (to review)**. For each note, a plain-text **script** is saved in `_notes_audio` next to the note. It shows exactly what will be read. Click **Open output folder**, open a script, and:
- delete anything you don't want to hear
- fix words that are spelled the way they are written, not the way they are said

Script lines:

| Line | Meaning |
|---|---|
| `# Heading` | A heading. A longer pause comes after it. The first one is the note's title. |
| `- item` | A list item. A short pause comes after it. |
| `-- anything` | **Not read.** Used for skipped tables and code (see below). Remove the `-- ` to have it read. |
| any other line | A paragraph. |

If you click **Make scripts** again, it asks before replacing scripts you may have edited.

> You can skip this step: **Make audio** makes the missing scripts by itself. Scripts you edited are kept.

### Step 3: Choose the settings

- **Voice**, **Speed**, **Words per subtitle**, **Format**, **Numbers as words:** the same as in Tab 5. See [Recommended voices](#recommended-voices).
- **Also merge all notes into one file:** joins all the notes in the list, in list order, into `notes_merged_<date>.mp3`, with a matching `.srt`. Needs ffmpeg.
- **Redo finished notes:** makes the audio again even if it is already there. You don't need this after editing a script: a note whose script changed is made again automatically.

### Step 4 (optional): Email a summary

Tick **Email a summary when the audio is done** and type the address in **To**. It can be any address, or several separated by commas.

The email has one entry per note:
- the title and length
- a short outline: each heading with its first sentence (no headings: the first sentences)
- where the audio and the original note are saved

**Attach the audio** is off by default. When it is on, the audio is attached up to 20 MB in total; bigger files are listed but not attached. If you merged the notes, only the merged file is attached.

**Sending from your Gmail (one-time setup):** Gmail does not accept your normal password from apps. It needs an **app password**:

1. Turn on **2-Step Verification**: [myaccount.google.com/security](https://myaccount.google.com/security).
2. Open [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords), type a name such as `readalong-studio`, and click **Create**.
3. Copy the 16-letter password. Google shows it only once.
4. In the tab, type your Gmail address in **From (Gmail)** and the app password in **App password**.
5. Click **Send test email**. Check your inbox, and the spam folder the first time.

Where the password is kept:
- **Not saved (default):** type it again after you restart the app.
- **Remember on this PC:** saved in Windows Credential Manager (macOS: Keychain). Needs `python -m pip install -U keyring` in the venv.
- **Environment variable:** set `READALONG_SMTP_PASSWORD` to the app password. It is used when the password box is empty.

The password is **never** saved in the project or in Git. The **To** and **From** addresses are saved in `email.json` in a `.readalong-studio` folder in your user folder, so you don't type them each time.

**No sender set up?** Leave **From** and **App password** empty. Instead of sending, a ready email draft `email_<date>.eml` is saved in `_notes_audio`. Double-click it to open it in your mail app, then send it.

> Changing your Google password cancels all app passwords. Create a new one and type it in again.
> Work (Microsoft 365) accounts are not supported for sending. Use a personal Gmail account.

### Step 5: Make the audio

Click **Make audio**. The log shows each note. When it is done, the email is sent (if ticked).

### Where the files are saved

In a **`_notes_audio`** folder next to your notes. For example, for `C:\Users\<you>\Notes\Books to read.docx`:

```
Notes\
├── Books to read.docx
└── _notes_audio\
    ├── Books to read.txt     <- the script (edit it, then Make audio again)
    ├── Books to read.mp3
    ├── Books to read.srt     <- word-highlighted subtitles
    ├── notes_merged_2026-12-18.mp3 / .srt   <- if you ticked merge
    └── email_2026-12-18_0945.eml            <- only if no sender is set up
```

If two notes have the same name but a different type (`Ideas.docx` and `Ideas.pdf`), the type is added: `Ideas_docx.mp3`, `Ideas_pdf.mp3`.

> **Tip:** keep your notes in a **OneDrive** folder. The audio is then on your phone too, in the OneDrive app, at the path shown in the email.

### How tables are read

| Table | How it is read |
|---|---|
| A header row and up to 12 rows | "A table with 2 rows: Book, Author and Status." Then one line per row: "Book: Confessions of an Advertising Man. Author: David Ogilvy. Status: Reading." |
| Two columns (label and value) | "Version: 26.0.3." |
| No header row | The cells of each row, separated by commas. |
| One column | Each cell as a list item. |
| More than 12 rows | "A table with 40 rows, skipped." The rows are kept in the script as `--` lines. To have it read, follow the note in the script. |

A **header row** is a first row of short labels without numbers. In Word, the table must be a real table (**Insert → Table**), not text lined up with tabs or spaces.

### What else is cleaned

- **Links:** a web address is read as "link to example.com". A Markdown link `[text](address)` is read as its text.
- **Emojis** and picture symbols are removed. `°C` becomes "degrees Celsius", `&` becomes "and", `->` and `→` become "to".
- **Code, log lines and long paths** are not read. They stay in the script as `-- (code, log or path - not read)` lines.
- **PDF:** repeated headers and footers, page numbers, and words split with a hyphen at the end of a line are fixed. Bigger text is used as a heading.
- **Word:** headings use the **Heading 1/2/3** and **Title** styles. Bulleted and numbered lists become list items. Use these styles in your notes for better pauses.

### Your own words: `pronunciations.txt`

Kokoro may say short names and abbreviations wrong. Add a `pronunciations.txt` file with one `word = how to say it` per line:

```
# my words
PWE = P W E
AECOsim = ay-ko-sim
CS0838300 = case 0838300
```

Put it in the **project folder** (used for all notes), or next to your notes (used only for those notes, and it wins). Words are matched as whole words, with the same capital letters. The script `.txt` keeps your spelling; only the audio and `.srt` use the new form. After changing it, make the audio again with **Redo finished notes**.

### Good to know

- **Scanned PDFs** (pictures of pages) are not supported yet. They need text recognition (OCR).
- **Old Word files (`.doc`):** open them in Word and use **File → Save As → Word Document (.docx)**.
- **Password-protected PDFs** cannot be read.
- **Two-column PDFs** may be read in the wrong order. Check the script.
- **English only** for now.

---

## Terminal Version (no window)

### Tabs 1 to 4

```
python Transcript-generator-widget.py --cli
python Transcript-generator-widget.py --cli "C:\path\to\file.mp4"
```

After you give a file or folder, it asks what to do:
- Press **Enter** to make the transcript video (audio) or colored subtitles (video).
- Type **t** for transcript only (`.txt` + `.srt`).
- Type **v** to make the transcript video from the existing `.srt` (no transcribing).
- Type **p** for a plain MP4 (black screen, no text, no transcribing).
- Type chapters, such as `4,14,7`, to cut. `chapters.txt` must be next to the media file.
- Type **m** to merge all the files in the folder, sorted by name.
- Type **s** to split an audiobook into chapters (all chapters, `.mp3` + `.srt` + `.txt`). The files go to the `<name>_chapters` subfolder.

With **Enter** or **t**, if a file is too long to transcribe in one go, it asks how many parts to cut it into. Press Enter for the suggested number, or type `0` to stop. See [Very long files](#very-long-files).

### Find chapters: `chapter_finder.py`

The same as **Find chapters** in Tab 4. It saves `chapters.txt` next to the book. Then `--cli` with **s** splits it.

```
python chapter_finder.py "My Book.mp3"
python chapter_finder.py "My Book.mp3" --expected 24
python chapter_finder.py "My Book.mp3" --transcripts "C:\Users\me\Documents\transcripts"
```

| Option | Meaning |
|---|---|
| `--expected N` | Number of chapters you expect. Used only when there is no transcript. `0` = find out (default) |
| `--transcripts FOLDER` | Another folder with the book's `.srt` files (if you set **Save .txt/.srt to** in Tab 1) |

### Tab 5: `epub_to_audio.py`

The EPUB tab has its own terminal commands. It does the same work as the window, with the same files and settings. Run the three steps in order:

```
python epub_to_audio.py extract "My Book.epub"
python epub_to_audio.py sample "My Book_text" --only 5 --voices bm_lewis bm_george af_heart
python epub_to_audio.py speak "My Book_text" --only 5
```

| Command | Purpose |
|---|---|
| `extract <epub>` | Convert an EPUB into chapter `.txt` files |
| `sample <folder>` | Make short voice samples for comparison (saved in `_samples`) |
| `speak <folder>` | Make audio and `.srt` files for chapters (saved in `_audio`) |

| Option | Used with | Meaning |
|---|---|---|
| `--only N [N ...]` | sample, speak | Only matching chapters: numbers (`5 7`) or name parts (`Prologue`). See below |
| `--voice NAME` | speak | Voice to use (default `bm_lewis`) |
| `--voices NAME [NAME ...]` | sample | One or more voices to compare |
| `--speed X` | sample, speak | Speaking speed from 0.5 to 2.0 (default 1.0) |
| `--format mp3\|wav` | sample, speak | Output format (default mp3) |
| `--no-numbers` | sample, speak | Keep digits as they are (subtitles may drift) |
| `--captions read\|announce\|skip` | sample, speak | Figure and table captions (default `read`). See [Figure and table captions](#figure-and-table-captions) |
| `--words-per-line N` | speak | Words per subtitle, `0` = whole sentence (default 0) |
| `--align [MODEL]` | speak | Exact word timing with Whisper (default model `base`) |
| `--out FOLDER` | extract, speak | Choose a different output folder |
| `--overwrite` | extract, speak | Extract again / redo chapters that already have audio |

Stop with **Ctrl+C** and run the same command later to continue. Finished chapters are skipped.

#### How `--only` picks chapters

`--only` matches the **chapter file names** in the folder, not the chapter titles inside the book. (In the window, you select the chapters in the list instead.)

Extract numbers the saved files in reading order: `01_`, `02_`, `03_` and so on. Skipped sections get no number. So the number is the file's position in the folder, **not** the chapter number printed in the book:

```
My Book_text\
├── 01_Foreword.txt
├── 02_Prologue.txt
├── 03_Introduction.txt
├── 04_Part_One.txt
├── 05_Chapter_1.txt      <- --only 5
├── 06_Chapter_2.txt
...
└── 14_Chapter_10.txt
```

| You type | It matches | Example |
|---|---|---|
| A **number** | The file that **starts with** that number and `_` | `--only 5` → `05_Chapter_1.txt` |
| **Text** | Every file whose name **contains** that text (case is ignored) | `--only Prologue` → `02_Prologue.txt` |

```
python epub_to_audio.py speak "My Book_text" --only 5            # one chapter
python epub_to_audio.py speak "My Book_text" --only 5 6 7        # several chapters
python epub_to_audio.py speak "My Book_text" --only Prologue 5   # numbers and text together
python epub_to_audio.py speak "My Book_text"                     # no --only = all chapters
python epub_to_audio.py speak "My Book_text" --captions skip     # do not read figure captions
```

Good to know:
- `5` and `05` both mean `05_`. It does **not** match `15_` or `50_`.
- **Text can match more than you expect.** `Chapter_1` also matches `Chapter_10`, `Chapter_11` and so on. To pick exactly one file, use its number.
- **The order you type is ignored.** `--only 7 5` still makes 5 first, then 7, in folder order.
- `sample` uses the **first** matching file.
- If nothing matches, the script lists all file names. You can also run `dir "My Book_text"` (Windows) or `ls "My Book_text"` (macOS).

### Tab 6: `notes_to_audio.py`

The same work as the Notes to audio tab, with the same files and settings. Turn on the venv and go to the project folder first.

```
python notes_to_audio.py script "Books to read.docx" "Memory.pdf"
python notes_to_audio.py speak "Books to read.docx" "Memory.pdf"
python notes_to_audio.py speak "C:\Users\<you>\Notes" --merge --email me@gmail.com
python notes_to_audio.py test-email me@gmail.com --sender me@gmail.com
```

| Command | What it does |
|---|---|
| `script <notes>` | Make the editable scripts (Step 2). Existing scripts are kept; add `--redo` to replace them. |
| `speak <notes>` | Make the audio and `.srt` (missing scripts are made first). |
| `test-email <to>` | Send a test email to check the setup. |

`<notes>` can be files or folders. Options for `speak`:

| Option | Meaning |
|---|---|
| `--voice bm_lewis`, `--speed 0.9` | Voice and speed |
| `--wav` | Keep WAV instead of MP3 |
| `--redo` | Make finished notes again |
| `--merge` | Also join all notes into one file |
| `--email me@gmail.com` | Send the summary to this address |
| `--sender me@gmail.com` | Send from this address. Default: the **From** saved in the window. |
| `--attach` | Attach the audio to the email |

In the terminal, the app password comes from the `READALONG_SMTP_PASSWORD` environment variable, or from **Remember on this PC**. Without one, a draft `.eml` is saved instead. To set the variable for the current PowerShell window:

```powershell
$env:READALONG_SMTP_PASSWORD = "abcdefghijklmnop"
```

---

## Changing Default Settings

The window starts with the values at the top of the scripts. Change them there to set new defaults.

**Tabs 1 to 4:** at the top of `Transcript-generator-widget.py`:

```python
MODEL = "small"
LANGUAGE = "en"
OUTPUT_MODE = "video"              # "text", "video", "srt" (video from existing .srt) or "plain" (black MP4)
WORDS_PER_SUBTITLE = 6             # words on each line in the .srt files
FONT_SIZE = 48
LINE_HEIGHT = 72                   # about 1.5 x FONT_SIZE
WORDS_PER_LINE = 7
SCROLL_TIME = 0.4
SPOKEN_COLOR = (215, 225, 240)     # (red, green, blue), 0-255
CURRENT_COLOR = (51, 170, 255)     # sky blue
UNSPOKEN_COLOR = (70, 80, 100)
FONT_PATH = r"C:\Windows\Fonts\segoeui.ttf"   # optional: another font

# Very long files (Transcribe tab)
PART_HOURS = 2                     # suggested length of each part, in hours
PARTS_FOLDER_SUFFIX = "_parts"     # My Book.mp3 -> My Book_parts

# Split audiobook tab
SPLIT_BITRATE = "64k"              # .mp3 quality for each chapter
SPLIT_FOLDER_SUFFIX = "_chapters"  # My Book.m4b -> My Book_chapters
```

**Find chapters (Tab 4):** at the top of `chapter_finder.py`:

```python
SILENCE_DB = -35            # quieter than this counts as a pause. Noisy recording: try -30
MIN_SILENCE = 1.0           # shortest pause that is listed, in seconds
CHAPTER_SILENCE = 3.0       # no transcript: a pause this long can be a chapter break
MIN_CHAPTER_MINUTES = 5     # no transcript: chapters are at least this long
MIN_HEADING_GAP = 60        # two announcements closer than this (s): keep the first
SNAP_BEFORE = 10.0          # look this far back (s) for the pause to cut in
LEAD_IN = 0.4               # each chapter starts this much (s) before the first word
OPENING_MIN = 20            # first chapter later than this (s): the part before it is "Opening"
TITLE_MAX_WORDS = 8         # words kept after "Chapter Two" as the title
HEADING_WORDS = ("chapter", "part", "book")    # followed by a number
SECTION_WORDS = ("prologue", "epilogue", "introduction", ...)   # on their own
PREVIEW_BEFORE = 5          # Listen to start: seconds before the chapter start
PREVIEW_LENGTH = 25         # ... and the length of the clip
```

**Tab 5:** at the top of `epub_to_audio.py`. These are used by both the window and the terminal commands:

```python
DEFAULT_VOICE = "bm_lewis"      # try also: af_heart, am_michael, bm_george, bf_emma
DEFAULT_SPEED = 1.0             # 0.9 is good for listen-and-repeat
NUMBERS_TO_WORDS = True         # 1984 -> nineteen eighty-four
TTS_WORDS_PER_SUBTITLE = 0      # 0 = whole sentence per subtitle
ALIGN_MODEL = "base"            # Whisper model for exact timing
SAMPLE_CHARS = 600              # length of the voice sample
PAUSE_SENTENCE = 0.25           # seconds of silence after each sentence
PAUSE_PARAGRAPH = 0.6           # ... after each paragraph
PAUSE_HEADING = 1.0             # ... after the chapter title
MIN_CHAPTER_WORDS = 80          # shorter sections are skipped by Extract
MP3_BITRATE = "64k"             # mono speech: clear and small
FIGURE_CAPTIONS = "read"        # "read", "announce" or "skip" for figure/table captions
PAUSE_CAPTION = 1.0             # seconds of silence before and after an announced caption
```

The pauses follow the speed: at speed 0.8, they are a little longer too.

**Tab 6:** at the top of `notes_to_audio.py`. Voice, speed, numbers and the pauses after sentences, paragraphs and headings come from `epub_to_audio.py` above.

```python
TABLE_MAX_ROWS = 12                  # bigger tables are skipped (you can turn them back on)
PAUSE_ITEM = 0.35                    # seconds of silence after each list item
OUT_FOLDER_NAME = "_notes_audio"     # where the scripts and audio go
PRONUNCIATION_FILE = "pronunciations.txt"
SMTP_HOST = "smtp.gmail.com"         # Outlook.com: smtp-mail.outlook.com
SMTP_PORT = 587
ATTACH_LIMIT_MB = 20                 # Gmail allows 25 MB per email
```

---

## Troubleshooting

### Setup and starting

| Message | What to do |
|---|---|
| `No module named whisper` / `No module named 'PIL'` | Turn on the venv (How to Start, step 2), then `python -m pip install -U openai-whisper pillow`. |
| `kokoro-onnx is not installed` | Turn on the venv, then `python -m pip install -U kokoro-onnx soundfile`. |
| Installing kokoro-onnx fails | The venv uses Python 3.14 or newer. Create it again with Python 3.12 (setup step 3). |
| Tab 5 says *This tab needs epub_to_audio.py* | Put `epub_to_audio.py` in the same folder as `Transcript-generator-widget.py`. The message also shows the exact problem. |
| Tab 6 says *This tab needs notes_to_audio.py and epub_to_audio.py* | Put both files in the same folder as `Transcript-generator-widget.py`. The message also shows the exact problem. |
| `Missing kokoro-v1.0.onnx` / `Missing voices-v1.0.bin` | Download both files into the `models` folder (setup step 4). |
| `No module named 'tkinter'` / `_tkinter` | macOS: `brew install python-tk@3.12`. Windows: reinstall Python from python.org with **tcl/tk** ticked. Or use the terminal version. |
| `ffmpeg not found` | macOS: `brew install ffmpeg`. Windows: `winget install --id Gyan.FFmpeg -e`, then reopen PowerShell. |
| `ffmpeg not found - keeping WAV` (Tab 5) | Same as above. Until then, Tab 5 makes `.wav` files. |
| `running scripts is disabled` (Windows) | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once. |
| `curl` fails in PowerShell | Type `curl.exe`, not `curl`. |
| The window does not open | Read the terminal. The error is shown there. |

### Tabs 1 to 4

| Message | What to do |
|---|---|
| `No words found` | The file has no clear speech, or the **Language** setting is wrong. |
| `MemoryError: Unable to allocate ...` / **File too long** | The file is too long to transcribe in one go. Choose a number of parts in the pop-up (about 2 hours each). See [Very long files](#very-long-files). |
| `... is too long to transcribe in one go` | You clicked **Cancel** in the pop-up. Run it again and choose a number of parts, or cut the file first in Tab 2 or Tab 4. |
| `No subtitles for ...` | **Video from existing .srt** needs `<name>.srt` next to the audio, with the same name. Make one first with **Transcript only**. |
| `No subtitles found in ...` | The `.srt` is empty or not in the normal `.srt` format. |
| `No audio files found. This option converts audio files only.` | **Plain MP4** and **Video from existing .srt** work on audio files. Video files are skipped. |
| `Bad time ... Use a dot before milliseconds` | Write `01:01:20.250`, not `01:01:20:250`. |
| `Line N needs exactly 3 parts` | That chapter line needs `number, start, end`, with two commas. |
| `These chapters are not in the list` | A number you typed is not in the chapter list. |
| `Do not mix audio and video files` | Merge only audio files or only video files. |
| `... has no sound` | A video without sound cannot be merged with converting. Remove it from the list. |
| `Font not found` | Change `FONT_PATH` at the top of the script. |
| `... has no chapter list inside` | The audiobook has no chapters stored in it. Click **Find chapters**, or create `chapters.txt` next to it (see Tab 2). |
| `Find chapters needs chapter_finder.py` | Put `chapter_finder.py` in the same folder as `Transcript-generator-widget.py`. |
| Find chapters finds too few chapters | Make a transcript first (Tab 1, Transcript only), or set **Chapters expected**. |
| Find chapters finds too many chapters | With a transcript: delete the wrong lines in `chapters.txt`. Without: set **Chapters expected**, or raise `CHAPTER_SILENCE` in `chapter_finder.py`. |
| A chapter starts a little too early or late | Select it, click **Listen to start**, then change its start (and the end of the chapter before it) in **Edit chapters.txt**, and click **Reload**. |
| `Parts without a transcript: ...` | Some parts of a long book have no `.srt` yet. Transcribe them in Tab 1, or add those chapters in `chapters.txt`. |
| `... chapters.txt in this folder belongs to ...` | The `chapters.txt` was made for another book. Put each audiobook in its own folder. |
| `Cannot read ... without DRM?` | The file is protected or damaged. Protected audiobooks cannot be split. |

### Tab 5: EPUB to audio

| Message | What to do |
|---|---|
| `Cannot open ... Is it a real .epub file without DRM?` | The book is protected or damaged. Protected books cannot be read. |
| `No chapters found` | The book uses an unusual layout. Try another copy of the book. |
| `... already has chapter files` | The book was extracted before. Use that folder, or delete it to extract again (terminal: `--overwrite`). |
| `Unknown voice` | Use one of the names listed in the message. |
| `Speed must be between 0.5 and 2.0` | Change the speed. |
| `No chapter matches` (terminal) | Use a number or name from the list the script prints. See [How `--only` picks chapters](#how---only-picks-chapters). |
| `Exact timing needs Whisper` | Turn on the venv, then `python -m pip install -U openai-whisper`. |
| The highlight is a little early or late | Normal for syllable timing. Tick **Exact timing with Whisper** (terminal: `--align`). |
| A number is read strangely | Write it as words in the chapter `.txt` file, then make that chapter again with **Redo finished chapters**. |
| A figure caption is read in the middle of the text | Set **Figure captions** to **Announce** or **Skip** (terminal: `--captions`), then make the chapter again with **Redo finished chapters**. |
| A caption is not found, or a normal line is treated as one | Captions are found by their first word and number (see [Figure and table captions](#figure-and-table-captions)). Edit or delete that line in the chapter `.txt` file. |

### Tab 6: Notes to audio

| Message | What to do |
|---|---|
| `Word files need python-docx` / `PDF files need pdfplumber` | Turn on the venv, then `python -m pip install -U python-docx pdfplumber`. |
| `... looks like a scanned PDF` | The PDF has pictures of pages, not text. Not supported yet. |
| `... is an old Word file (.doc)` | Open it in Word and use **File → Save As → Word Document (.docx)**. |
| `Cannot open ... without a password?` | The PDF is protected or damaged. |
| `No text found in ...` | The note is empty, or all its text is in pictures. |
| `... has nothing to read` | Every line in the script starts with `--`. Remove `-- ` from the lines you want read. |
| A table is read strangely | Edit the table lines in the script, then **Make audio** again. |
| A word is said wrong | Add it to `pronunciations.txt`, then **Make audio** with **Redo finished notes**. |
| `The mail server did not accept the sign-in` | Use a Gmail **app password**, not your normal password. If you changed your Google password, create a new app password. |
| `Could not send the email through ...` | Check the internet connection. Some work or school networks block sending mail from apps. |
| `Not a valid email address` | Check the **To** and **From** fields. Separate several addresses with commas. |
| `To remember the password, install keyring` | `python -m pip install -U keyring`, or leave **Remember** off. |
| `Email not sent ... Draft saved instead` | **From** or the app password is empty. Open the `.eml` and send it, or set up the sender (Tab 6, Step 4). |
| The test email is not in the inbox | Look in the spam folder. |
| `Merging needs ffmpeg` | Install ffmpeg (setup step 2). |

### All tabs

| Message | What to do |
|---|---|
| `Cannot replace ... Close it in your player` | The `.mp3` is open in a player. Close it and try again. |
| `... chapter(s) failed` / `... note(s) failed` | Run it again. Finished chapters and notes are skipped and the failed ones are retried. |
