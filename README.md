# Voice → Excel Filler (offline, Windows & Ubuntu, Japanese/English)

> **English** version first, **日本語** version below.
> 英語版が上、[**日本語版はこちら**](#日本語) が下にあります。

Hold a hotkey, say a column keyword and a number, release. It lands in that
column in your Excel file. Speech recognition runs entirely on your machine
(via [faster-whisper](https://github.com/SYSTRAN/faster-whisper)) — no cloud
calls, works with no internet after the one-time model download.

**New to the app?** Follow [Setup](#setup-windows) step by step — it
covers installing Python, the app, the speech model and the microphone,
and ends with a practice run on a sample sheet. On Ubuntu, see
[Setup (Ubuntu)](#setup-ubuntu) instead.

## How it works

1. Hold the hotkey (default: backtick `` ` ``) and speak, e.g.:
   *「体重七十二点五 体温三十七」* (weight seventy-two point five, temperature
   thirty-seven)
2. Release. The app transcribes it locally, finds your keywords (体重,
   体温), and writes `72.5` and `37` into those columns — in the
   **current row**.
3. Say **「次の行へ」**（next row）to move to a new row.
4. Say **「取り消して」**（undo）to clear the last value you set, in case it
   misheard.

You can say several keyword+number pairs in one breath — it splits them
automatically. Numbers can be spoken as kanji numerals (七十二) or plain
digits (72) — both work, as do decimals with 点 (七十二点五 = 72.5) and
negatives with マイナス (マイナス三 = -3).

### GUI language

There's an English/日本語 dropdown in the top-right of the window — it
switches all the buttons, labels, and log messages instantly and remembers
your choice for next time. This is separate from the *speech* language
(what you actually speak into the mic), which is fixed to Japanese in
`main.py` (`DEFAULT_LANGUAGE = "ja"`) since that's what you're using.

### Built for power electronics / transformer testing

This app is tuned for filling in transformer inspection data:

- **Domain vocabulary priming**: on top of your own configured keywords,
  every recognition attempt is also primed with a built-in glossary of
  ~60 common electrical-engineering and transformer-test terms (units
  like ボルト/オーム/ヘルツ, test items like 巻線抵抗/絶縁抵抗/耐電圧試験/
  変圧比/励磁電流/温度上昇, phase/structure terms, and judgement words
  like 合格/不合格/正常/異常). This helps Whisper recognize this jargon
  correctly even in columns or values you haven't explicitly configured
  (see `presets.py` → `EE_VOCABULARY` if you want to add more terms).
- **Numbers with units are handled automatically** — unit words attached
  to a spoken number (100メガオーム, 5ボルト, 3キロボルト, マイナス10度)
  are recognized as noise around the number, so you don't need to strip
  them yourself; just say the number naturally with its unit.

### Catching out-of-range numbers

For a number column with a realistic expected range (絶縁抵抗 should
usually read 50–500MΩ, say), set **"Expected range"** for that column in
"Configure Keywords..." — a min, a max, or both (leave either blank for
no bound on that side). If a spoken or manually-entered value falls
outside that range, it's still stored (never silently blocked or
discarded), but you'll see a log line flagging it — the same "inform,
don't block" approach as the "Expected values" feature for text columns.
This is often how a misheard digit or a misplaced decimal point shows
up, so it's worth setting ranges on your key measurement columns.

### Editing a cell directly

Double-click any cell in the spreadsheet grid to edit it right there —
type the new value, press Enter to save or Escape to cancel. This works
for any column type (number, text, or ID) and doesn't touch the "current
row" voice input is writing to, so you can fix an earlier mistake
without interrupting what you're currently recording. Number columns are
checked against their expected range (if one's configured) the same way
voice input is; clearing a cell (deleting all the text and pressing
Enter) empties it.

### Jumping to a specific row by ID (serial number / date)

Normally, values get written to the "current row" and you advance with
"next row". But if you flag a column as an **ID column** (in "Configure
Keywords..." — see below), saying that column's keyword + a value works
differently: instead of just storing the value, the app searches your
existing rows for a match and jumps to that row for the rest of the
utterance. This lets you go back and edit an existing entry instead of
always appending new ones.

- Works for **numeric/text IDs** (e.g. a serial number: "シリアル百一" →
  looks for a row where the ID column already equals 101) and for
  **dates** (e.g. "7月3日" → looks for a row where the date column already
  equals July 3rd of this year).
- If a matching row is found, you're switched to it — say other keywords
  and their values get written there. You'll stay on that row until you
  mention another ID or say "next row".
- If **no matching row is found**, a confirmation popup asks whether to
  create a new row with that ID. If you say no, nothing is written — the
  whole utterance (including any other values you said in the same
  breath) is dropped, so you don't end up with a half-filled row under
  the wrong ID.
- You can flag more than one column as an ID column (e.g. both a serial
  number and a date) — a match requires all the ID values mentioned in
  that utterance to match the same row.
- **IDs said one per breath belong to the same record.** Saying
  「日付は10月5日」, pausing, then 「製造番号はTR-90524です」 gives one row
  with both — the second ID completes the row the first one started (or
  is looked up together with it) instead of starting another row.
- **Serial numbers with letters are kept whole**: "TR-90524" is stored as
  `TR-90524`, not as the number 90524 (and never as −90524 because of the
  hyphen). Case, spaces and the hyphen don't matter when looking a row
  up, so a spoken "TR90524" finds a cell holding `TR-90524`. A prefix
  spelled out in katakana (ティーアール90524) is read as letters too.
- **Misheard letters still find the right row.** On noisy recordings the
  letters of a serial number are misheard far more often than its digits
  ("TR-90524" comes back as "DR90524" or "ER90524"). If nothing matches
  exactly but exactly one row has the same digits, that row is offered:
  live, a popup asks whether to use it; during an import it's used
  automatically. Either way the log says the row was matched by number
  only, and the sheet keeps its own spelling of the ID.
- **Two sanity checks when a new row is created** (log only — the row is
  still created as heard): a date more than a year from today (a
  misheard year, e.g. 2016 for 2026), and a serial number whose letters
  differ from the prefix every other entry in that column shares.

### Speaking a whole record in one go

You don't have to release the hotkey between fields. A full record can
be spoken as ordinary sentences, live or in a recording:

> 記録を開始します。本日の日付は2026年10月5日、対象の製造番号はTR-90524
> です。まず、巻線抵抗は100です。続いて、絶縁抵抗も100です。…最終的な
> 判定は合格とします。最後に備考として、外装に微小なかすり傷があります。
> 記録を終了します。

A few things make this work:

- **「記録を開始します」 / 「記録を終了します」 are understood as the start
  and end of a record** and never end up inside a value (a 備考 said last
  would otherwise swallow the sign-off).
- **Lead-in words are dropped from text values**: 「備考として、…」,
  「備考については…」 store just the remark. For a text value followed by
  another keyword, the start of the next sentence (「…。最後に」) isn't
  kept either.
- **One misheard keyword doesn't lose its field.** When most keywords in
  an utterance are recognized and one comes out as a sound-alike
  (励磁電流 → 麗児電流, 判定 → 犯定), it's recovered by pronunciation.
  This is deliberately strict — the pronunciation has to be the same,
  or one sound off for long keywords — because in a long sentence plenty
  of ordinary words are *nearly* a keyword (安定 vs 判定).
- **A keyword hidden inside its own value still counts.** If 極性 itself
  is misheard but 減極性 is there (「特定は減極性である…」), 減極性 is
  stored.
- **You're told when something wasn't stored.** If whole sentences follow
  the last recognized value and no keyword is found in them — usually a
  field whose keyword was misheard beyond recovery — the log quotes that
  text instead of dropping it silently.
- **Several units in one breath become separate rows.** If the speaker
  never pauses long (the app then hears one long entry), a serial number
  or date that comes up again with a different value — after values were
  given for the previous unit — starts a new record. An ID corrected
  before any value is given just replaces the first one.
- **Corrections inside a sentence**: after いや / じゃなくて / 訂正 / 失礼,
  the value that follows wins (「0.45、じゃなくて0.46」 → 0.46).
- **Remarks may name measurements**: in 「備考として、励磁電流と温度上昇が
  基準値を超えているため…」 the column names stay part of the remark; a
  name only starts a new field when its value follows (「…判定は合格」).
  A short value loses a trailing です (「正常です」 → 正常), a whole sentence
  keeps it.
- **Voice commands work mid-utterance, in order**: 「巻線抵抗は100です。
  次の行へ。巻線抵抗は200です。」 fills one row, moves on, fills the next.
  A command has to stand as its own clause, though — 次の行 buried inside
  other words (次の行程, or a garbled transcription) is not a command, and
  the log says so.

### Filling in words, not just numbers

By default every column expects a number. If you have a column that
should store a word or short phrase instead — a status (正常/異常), a
name, a category, a note — flag it as a **Text column** in "Configure
Keywords...".

**For a column with a known, limited set of valid values** (a 判定
column that's always 合格/不合格/要再検査, a 極性 column that's always
減極性/加極性, and so on), list them under **"Expected values"** for
that column, comma-separated. The app then matches your speech directly
against that list — including phonetic matching for mishearings (e.g.
"減局性" gets recognized as "減極性" since they sound the same) — rather
than trying to strip filler words with generic rules. This is much more
reliable: real speech has far more filler patterns
（というか、としては、みたいな、という感じで...) than any fixed
strip-list can cover, but matching against a known vocabulary sidesteps
the problem entirely. Saying 「判定としては非常に合格という感じです」
correctly stores just **合格**, filler and all, because 合格 is what it's
looking for.

Phonetic matching never guesses between two values. If a garbled
transcription sounds about equally like more than one expected value
(e.g. "原極性", which is no closer to 減極性 than to 加極性), the app
treats it as *no match*: the cleaned text is stored as heard and a log
line flags it for you to check, instead of one of the two values being
written as if it had been recognized. The same goes for a fragment that
every value shares ("極性" on its own).

**For a serial-number ID column**, "Expected values" holds the serial's
letters instead: `TR` (or `TR-` to store TR-90525 with a hyphen; several,
comma-separated, if more than one kind is in use). A serial heard with
one letter off (DR90525, BR90525) or with no letters at all (90525) is
then stored with those letters, and the log says so. Serials are also
written the way the expected value is (`TR-` stores TR-90525 even when
Whisper leaves the hyphen out). It also keeps the
recognition hint from repeating a misheard serial: without it, a first
unit heard as DR90525 made Whisper hear DR for every unit after it.

**For free-form text** (notes, names — anything without a fixed set of
valid values), leave "Expected values" blank. The app falls back to
generic cleanup: it strips a leading particle (は/が/を etc.) and a
trailing polite ending (です/でした/だ etc.) if present, so "は正常です"
becomes "正常". This is the same behavior as before, but it's now a
*fallback*, not the primary strategy — if a column has expected values
configured and nothing in your speech matches any of them, you'll see a
log line telling you it fell back to generic cleanup, so you can tell
whether to add a missing value to the list or fix a mishearing.

If the sheet has exactly one free-text column (備考, say), a whole
sentence heard with no keyword at all, after a unit's other values,
is taken as that unit's remark — its 「備考として、」 was most likely lost
— and stored there with a warning in the log. A sentence like that in
the middle of a unit (more than one measurement still empty) is not.

Number columns and text columns can both appear in the same breath, e.g.
*「名前は田中さん 体重七十二点五 ステータスは正常です」* correctly fills
名前=田中さん, 体重=72.5, ステータス=正常, all from one utterance.

Text columns are matched by exact/fuzzy keyword the same way as number
columns — the only difference is what happens to the value afterward.
(Text columns aren't auto-detected — Japanese has genuine ambiguous cases
like 十分, which can mean "10 minutes" or "enough" depending on context,
so guessing automatically would occasionally misfire. Flagging the column
explicitly avoids that.)

A related fix worth knowing about: if a column's own keyword happens to
be a substring of its own value — 極性 (polarity) is literally contained
within 減極性/加極性 (its two possible values), 電圧 within 耐電圧試験,
and so on, a common pattern in Japanese technical vocabulary — the app
used to mistake that second occurrence for a fresh trigger and split one
entry into two garbled fragments. That's fixed: a keyword's own value is
no longer mistaken for a repeat of the keyword itself.

### Hands-free session (no hotkey to hold)

Click **"● Start session"** (bottom right) and just talk — no hotkey.
The app listens continuously, cuts what you say into entries at pauses
(about 1.2 seconds, the same rule as importing a recording), and
recognizes each entry in the background while it keeps listening.
Click **"■ Stop session"** to end it; it also ends by itself after the
time limit (30 minutes by default — set it in Speech Settings).

If you never pause for long, an entry is cut after 30 seconds at the
latest — at the best short gap in its last few seconds, so a word or a
number isn't split in half.

**Nothing is written to the sheet during a session.** Each entry
appears in the log exactly as it was heard, with a short preview of
what it would write and any warnings, e.g.

    [3:12] 製造番号はTR-90524です。巻線抵抗は100です   →  [製造番号=TR-90524]  巻線抵抗=100
    [3:20] えーと   →  (nothing to write)

so you can see on site whether it's understanding you. When the session
ends, the **review window** opens:

- every entry, ticked, with what it will write; yellow lines need a look
  (nothing recognized, or a warning such as an ambiguous value)
- click ☑ to leave an entry out; double-click a transcription to correct
  a misheard word — the preview follows, and the original stays visible
  below the list
- select a line and press **▶ Play** to hear that piece of the recording
- **Apply** writes the ticked entries, in the order they were spoken
  (new rows are created automatically, as with an imported recording);
  applied lines are greyed out and can't be applied twice

**Kept for every session**, in a `voice_sessions` folder next to the
spreadsheet:

- the backup recording (`.wav`, about 55 MB per 30 minutes)
- the transcript (`.transcript.jsonl`) — every entry exactly as heard,
  with its position in the recording. The app never edits it;
  corrections made in the review window are not written back.

**"Review transcript..."** (bottom right) opens a saved transcript in
the same review window — to apply a session later, or to re-process it
after changing keywords or expected values, without recognizing the
audio again.

Also: a short tone after each entry (high when it would write
something, low when no keyword was heard; `"session_beeps": false` in
`app_settings.json` turns it off). Push-to-talk is unchanged and still
writes immediately; the hotkey is ignored while a session is running.
"Import Recording" is unchanged too and also writes immediately.

### Telling our side from the client (Bluetooth earphone)

At a witness test the client talks too, and none of that should end up
in the sheet. If our side's inspector wears a **Bluetooth earphone with
a microphone**, a session can tell who is speaking:

1. Connect the earphone as a headset (it must appear under Windows
   Settings → Sound → **Input**).
2. In **"Speech Settings..."** choose it as **"Bluetooth earphone"**,
   and choose the PC's own (or an external) microphone as
   **"Microphone"** — not the earphone.
3. Start a session as usual. The log says speakers are being told
   apart.

The main microphone hears everyone and is what gets transcribed. The
earphone's microphone, right at its wearer's mouth, is only used to
decide who spoke each sentence: when it is much louder than its usual
background, the wearer was speaking (**our side**); otherwise it was the
**client**. The threshold adjusts itself to the voice, the earphone and
the room — there is nothing to tune. This is the speaker detection of
the LR-system minutes project (`speaker_detector.py`, ported with its
author's permission).

- Only **our side's** sentences can fill the sheet. The client's are
  logged as `(client)` and shown greyed out and unticked in the review
  window; nothing of them is written.
- Each line shows the earphone's evidence: 「［自社 82%］…」 means 82 % of
  the speech in that sentence was its wearer's (above 30 % counts as our
  side; `"speaker_share": 0.2` in `app_settings.json` changes that). Only
  time in which someone is speaking counts — the main microphone tells —
  so pauses and Whisper's loose sentence ends don't count against the
  wearer. In the two-person test this put our side at 62–97 % and the
  client at 0–17 %. A value near 30 % is a close call worth checking.
- When Whisper puts both people's words into one piece of text, it is
  cut into sentences (at 。？！ or a pause in Whisper's word times) and
  each sentence gets its own speaker — never in the middle of a sentence,
  where word timing is too rough. Each speaker's turn is its own line in
  the review window, so our side's sentences either side of a client
  remark stay separate. (Word times make recognition a little slower in
  such sessions.)
- The earphone's timing is taken from when its sound arrives, not from
  its own sample count: Bluetooth delivered 0.3 % too little in the
  first test, which would have put it 11 s out of step after an hour.
- The transcript keeps every sentence with its speaker, and the
  earphone's sound is kept next to the session's recording
  (`…_bt.wav`), so the session can be used for minutes later.
- **Everyone on our side who reads out values must wear an earphone** —
  anyone else counts as the client. Likewise, a judgement the *client*
  says (「変圧比試験は合格とします」) is not entered.
- 30 seconds in, the log warns if the earphone hears nothing louder than
  background noise (not connected as a headset, muted, or its wearer
  hasn't spoken yet).
- Push-to-talk and "Import Recording" don't use the earphone; they work
  as before.
- **Re-processing a session.** "Import Recording..." on a session's
  backup recording (`voice_sessions\….wav`, with its `…_bt.wav` next to
  it) offers to process it again *as a session*: cut into entries,
  recognized, speakers told apart with the current method, then the
  review window. A new transcript is written
  (`…_reprocessed.transcript.jsonl`; the old one is kept). Useful after
  the speaker detection improves, or to make minutes from a corrected
  transcript. Sessions keep the earphone's timing (`…_bt.timing.json`)
  for this.

### Minutes of a witness test (議事録)

After a session recorded with the Bluetooth earphone, **"Minutes..."**
(bottom right) writes the minutes of the test as a Word file — the
points discussed with the client, what each side asked and answered,
their status (合意済み / 継続協議 / 保留), and the actions agreed with who
does them and by when. It is the LR-system minutes project's method,
ported with its author's permission (`minutes/`): a local LLM reads the
labelled transcript in two stages. Nothing leaves the PC.

1. Click **"Minutes..."** and choose the session's transcript
   (`voice_sessions\….transcript.jsonl` next to the sheet).
2. Fill in the header: test name, location, date (the session's), and
   the attendees of each side (remembered for next time).
3. **"Write minutes"**. It takes a few minutes for a 30-minute test; the
   status line shows the progress. The speech model is taken off the
   graphics card while the LLM works (both don't fit on an 8 GB card)
   and loaded again afterwards, so sessions and push-to-talk wait.
4. The minutes are saved next to the sheet as
   `議事録_<session>.docx`, and the app offers to open them.

When the sheet is open, the minutes start with a **試験結果** table: the
values of the units whose serial number was said in the session, taken
straight from the sheet — exact, not the AI's retelling. The AI is then
told to cover only the exchanges with the client in 協議事項, not every
value read aloud. Items the AI lists anyway with nothing from the
client (already 合意済み) are left out, and the log says how many.

Needs **Ollama for Windows** and its model — see Setup, step 4b. A
session recorded without the earphone can still be used, but then it
isn't known who said what, and the minutes are less accurate. The LLM
writes what was said; read the minutes through before sending them. The
model and other LLM settings can be changed with
`"minutes": {"model": "qwen3.5:9b"}` in `app_settings.json`.

### Importing a full recording (not just live push-to-talk)

If you'd rather record a whole inspection session on a phone or recorder
while walking the site — many entries said back-to-back — and process it
back at the desk, click **"Import Recording..."** and pick the file
(`.wav`, `.mp3`, or `.m4a`).

What happens:

1. The file is decoded and resampled automatically (no ffmpeg install or
   extra setup needed — this reuses a decoder already bundled with the
   speech model).
2. The recording is split into individual entries automatically, based on
   pauses between them (roughly a 1.2 second gap counts as a break — say
   your entries with a deliberate short pause between them, the same way
   you'd release and re-press the hotkey). A stretch longer than 28
   seconds with no such gap (a script read straight through) is cut at
   its shortest breaks between sentences instead — Whisper hears 30
   seconds at a time, and one long stretch made it skip whole sentences
   at the joins.
3. Each entry is transcribed and applied through the **exact same
   pipeline** as a live push-to-talk press (and anywhere in an entry
   that Whisper wrote nothing for 2.5 s or more while someone was
   speaking — it skipped a whole stretch in the two-person test — that
   part is transcribed again on its own) — same keyword matching, same
   number/text/ID parsing, same noise cleanup and vocabulary priming.
4. Voice commands work mid-recording too — say **「次の行へ」** between
   entries to move to a new row, just like clicking "New Row" live.
5. Since this runs unattended, ID-column lookups that don't find a
   matching row are **auto-created** rather than popping up a
   confirmation for every entry (unlike live push-to-talk, which asks
   each time). A log line records every row that was created or matched
   this way, so you can review what happened afterward.
6. When it's done, a summary line tells you how many entries were
   applied vs. skipped (e.g. a segment Whisper couldn't get any words
   out of, or one with no recognizable keyword) — review the log and the
   sheet afterward, the same as you would after a batch of live entries.

A long recording can take a while to process (roughly proportional to
its length and whatever model size you've picked in Speech Settings) —
it runs in the background, so the app stays responsive, but expect it to
take real time for a long session, not be instant.

## Setup (Windows)

### What you need

- **Windows 10 or 11** (64-bit).
- **Python 3.10, 3.11 or 3.12** — 3.12 recommended. *Not* 3.13 or newer:
  some of the pinned packages (numpy 1.26, scipy 1.13) have no build for
  it and the install fails.
- **About 6 GB of free disk space**: ~1 GB for the packages, 1.5–3 GB per
  speech model, and 1.3 GB more for the optional GPU libraries.
- **A microphone.** A headset or an external USB microphone is strongly
  recommended: in the field tests a laptop's built-in microphone lost
  whole sentences, while an external one got 97–98% of the characters
  right.
- **Internet once**, to install the packages and download the speech
  model. After that the app works fully offline.
- *Optional:* an **NVIDIA graphics card** (GeForce/RTX/Quadro) with a
  current driver — `large-v3`, the most accurate model, is several times
  faster on one (see "Making recognition faster").

### 1. Get the app

Either clone it with git:

```
git clone https://github.com/TAKA-MEER/lr-demo.git
```

or download it from the GitHub page (**Code → Download ZIP**) and
extract it. Put it somewhere you can write to (e.g. `Documents`, not
`Program Files`). The folder that contains `main.py` is "the app folder"
below.

### 2. Install Python

Download Python 3.12 from <https://www.python.org/downloads/windows/>
and run the installer. On its first screen tick **"Add python.exe to
PATH"**, then click "Install Now" (it includes Tk, which the window
needs). To check, open a new PowerShell window and run:

```
python --version
```

It should print `Python 3.12.x`. (If it says the command isn't found,
the PATH box wasn't ticked — `py -3.12 --version` usually still works;
use `py -3.12` in place of `python` in the next step.)

### 3. Install the app's packages

Open PowerShell **in the app folder** (in Explorer: open the folder,
then type `powershell` in the address bar and press Enter) and run these
three commands one at a time:

```
python -m venv venv
venv\Scripts\python -m pip install --upgrade pip
venv\Scripts\pip install -r requirements.txt
```

The first creates a private Python environment for the app in a `venv`
folder (so it can't clash with anything else on the PC); the last one
downloads the packages and takes a few minutes. There's no need to
"activate" the environment — every command in this README calls
`venv\Scripts\python` directly, which also avoids PowerShell's "running
scripts is disabled on this system" error.

`sounddevice` needs no extra audio drivers (PortAudio comes with it), and
importing recordings needs no ffmpeg (a decoder comes with the speech
engine).

### 4. Optional: use an NVIDIA graphics card

With the app closed, run this once in the app folder (about 1.3 GB):

```
venv\Scripts\pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
```

The card's driver must support CUDA 12 (any driver from 2023 or later —
update it from nvidia.com if unsure). Then tick **"Use the NVIDIA
graphics card (GPU)"** in Speech Settings. The app checks the card,
driver and libraries before using it and says in the log what's missing
if anything is.

### 4b. Optional: minutes with a local LLM (Ollama)

Only for "Minutes..." (witness-test minutes). Needs an NVIDIA graphics
card with 8 GB or more.

1. Install **Ollama for Windows** from <https://ollama.com/download>
   (a normal installer — no Docker). It starts by itself and stays in
   the system tray.
2. In PowerShell, download the model once (about 6.6 GB):
   ```
   ollama pull qwen3.5:9b
   ```
3. If you installed the app before this feature, update its packages
   (adds `python-docx` for Word files):
   ```
   venv\Scripts\pip install -r requirements.txt
   ```

### 5. Start the app

Double-click **`start.bat`** in the app folder, or run:

```
venv\Scripts\python main.py
```

The push-to-talk hotkey is caught system-wide only when the app runs
**as Administrator** — right-click `start.bat` → "Run as administrator".
Without that, the hotkey may only work while the app's window is in
front. (Hands-free sessions and importing recordings don't use the
hotkey at all.)

### 6. First start: the speech model

The first start downloads the speech model from Hugging Face — the
status line reads "Loading speech model (first run may download it)..."
until it's ready. The default, `medium`, is about 1.5 GB. It's cached in
`%USERPROFILE%\.cache\huggingface`, and the app is offline from then on.

Pick the model in **"Speech Settings..."** (each size is downloaded the
first time it's chosen):

| your PC | model |
|---|---|
| NVIDIA graphics card (step 4 done) | `large-v3` — the most accurate; all field-test results here used it |
| no NVIDIA card, a recent fast CPU | `large-v3-turbo` — close to `large-v3`, several times faster |
| no NVIDIA card, older or slower PC | `medium` (default) |

A PC with no internet can use a model downloaded elsewhere: copy the
`%USERPROFILE%\.cache\huggingface` folder from a PC where the app has
already downloaded it. If a download fails, the app keeps the model it
had and the log says why.

### 7. Set up the microphone

- **Allow microphone access**: Windows Settings → Privacy & security
  (Windows 10: Privacy) → Microphone → turn on "Let desktop apps access
  your microphone".
- The app records from **Windows' default recording device** —
  choose your microphone under Settings → System → Sound → Input, or
  pick it in the app's **"Speech Settings..." → "Microphone"**. For a
  witness test with a Bluetooth earphone, see "Telling our side from the
  client".
- In that microphone's properties (same page), set the **input volume to
  about 80%** and turn **off** "Audio enhancements" / "Voice clarity" / noise suppression
  (also in Realtek, NVIDIA Broadcast and similar tools, if installed).
  They're made for calls: they mute the gaps between words, and Whisper
  then misses words or whole sentences.
- Speak 15–30 cm from the microphone and pause briefly (about a second)
  after each 「次の行へ」. Reading a little slowly helps: the best result
  so far (98%) came from a slow, clear reading.

### 8. Try it with the sample sheet

The `samples` folder has a ready-made transformer inspection sheet:

- `sample_transformer_inspection.xlsx` and its settings file
  `sample_transformer_inspection.xlsx.voice_config.json` — 製造番号 is
  the ID column (serial letters `TR-`), 極性/判定/備考 are text columns
  with their valid values, everything else is a number column.
- `practice_script.txt` — three units' worth of an inspection report to
  read aloud, and `practice_script_expected.txt` — what the sheet should
  contain afterwards.

Copy **both** sample files (the `.xlsx` and its `.voice_config.json`,
keeping their names) into a folder of your own, open the copy with
**"Open Excel File..."**, click **"● Start session"**, read the script,
click **"■ Stop session"**, then **"Apply ticked entries"** in the review window, and
compare the sheet with `practice_script_expected.txt`.

### Updating to a newer version

In the app folder, get the new files (`git pull`, or download the ZIP
again and copy it over the old folder — your `venv`, settings and sheets
are kept), then run `venv\Scripts\pip install -r requirements.txt`
again in case the packages changed.

## Setup (Ubuntu)

For running the app on the same Ubuntu PC as ROS 2 (Ubuntu 22.04 or
24.04, desktop). Everything works as on Windows — sheets, keywords,
importing recordings, the review window, the Bluetooth earphone and the
minutes — **except push-to-talk**: on Ubuntu you speak through
**"● Start session"** (see "Hands-free session"). A system-wide hotkey
on Linux needs root and can't see key presses under Wayland, Ubuntu's
default desktop, so the app doesn't offer one there.

1. **Get the app** — `git clone` the repository, or copy the folder
   (without `venv`; each PC builds its own).
2. **Install** — in a terminal, in the app folder:
   ```
   bash setup_ubuntu.sh
   ```
   It installs the system packages it needs (asks for your password),
   creates `venv/` and installs the Python packages. Ubuntu's own
   Python (3.10 on 22.04, 3.12 on 24.04) is fine. Running it again is
   safe — do so after updating the app.
3. *Optional:* **NVIDIA GPU** — install the driver once
   (`sudo ubuntu-drivers install`, then reboot; `nvidia-smi` should list
   the card), then run `bash setup_ubuntu.sh --gpu` and tick
   **"Use the NVIDIA graphics card (GPU)"** in Speech Settings.
4. *Optional:* **minutes (Ollama)** —
   `curl -fsSL https://ollama.com/install.sh | sh` (it then runs as a
   service), then `ollama pull qwen3.5:9b`.
5. **Start** — `bash start.sh` in the app folder. The first start
   downloads the speech model, as on Windows (into
   `~/.cache/huggingface`).
6. **Microphones** — Speech Settings lists them by the names Ubuntu's
   Settings → Sound shows. Pair the Bluetooth earphone in Settings →
   Bluetooth first; it is listed even while connected for music, and is
   switched to its headset (call) mode when a session starts — its sound
   then drops to call quality, which is normal for a Bluetooth
   microphone. Microphone names differ between Windows and Ubuntu, so
   choose them again on each PC (`app_settings.json` belongs to the PC,
   not the project).
7. **Text too small or too big?** The window follows Ubuntu's text
   scaling (Settings → Accessibility → Large Text, or the display
   scale). To set it yourself, add for example `"ui_scale": 1.5` to
   `app_settings.json` next to `main.py`.

## Using it

1. Click **"Open Excel File..."** and pick your `.xlsx`. If it's a brand
   new file, you'll be asked to type your column names once (Japanese is
   fine, e.g. 体重, 体温, 心拍数).
2. Click **"Configure Keywords..."** to review/edit which spoken words
   trigger each column (defaults to the column name itself — e.g. column
   "体重" defaults to trigger word "体重"). Add extra aliases separated by
   commas, e.g. `体重, たいじゅう, 重さ`. Since Japanese has no spaces
   between words, keep keywords short and distinct so they don't
   accidentally match inside an unrelated word. Check the **"ID column"**
   box for any column (serial number, date, etc.) that should be used to
   find/create a row rather than just filling in the current row, the
   **"Text column"** box for columns that hold words rather than numbers,
   and fill in **"Expected values"** where a column has a fixed set of
   values (see "Filling in words, not just numbers"). A workbook with no
   settings yet asks to do this when it's opened. If you
   have a lot of columns, the list scrolls — the "Save" button stays in a
   fixed footer at the bottom of the window regardless of how far you've
   scrolled.
3. Optionally click **"Set Hotkey..."** to change the push-to-talk key
   (e.g. `f9` if you'd rather not use backtick).
4. Hold the hotkey, speak, release. Watch the transcript box and the grid
   update. The file is saved to disk after every value, so you can close
   the app any time without losing data.
5. Or, instead of live push-to-talk, click **"Import Recording..."** to
   process a `.wav`/`.mp3`/`.m4a` file recorded elsewhere — see
   "Importing a full recording" above for details.

A settings file `yourfile.xlsx.voice_config.json` is created next to your
spreadsheet, storing your keywords, ID/text columns, expected values and
hotkey, so you don't have to redo them next time you open the same file
— **keep it next to the `.xlsx` when copying or moving the sheet**.
Another workbook with exactly the same columns starts with the settings
last saved for them. `app_settings.json` (next to `main.py`) remembers
the GUI language, speech settings and window size.

## Tuning accuracy

A few things now happen automatically to reduce mishearings:

- **Two hints before every clip**: Whisper copies the style of the text
  it is shown before the audio, so it gets
  - an **example sentence** built from the open sheet — today's date,
    the latest serial number and values, and each column's valid values
    (「本日の日付は2026年10月16日。製造番号はTR-90523です。巻線抵抗は120です。
    極性は減極性、加極性のいずれかです。…」). This steers formats as well as
    words: the serial keeps its letters and hyphen, the year comes out
    right.
  - the **word list**: your keywords/aliases, valid values, voice
    commands and the electrical-engineering glossary.
- **Phonetic fuzzy fallback**: if no keyword is found by exact text match,
  the app compares the *pronunciation* (via hiragana readings) of
  word-like chunks in the transcript against your keywords. If Whisper
  wrote a different but similar-sounding word (e.g. mistaking "体重" for
  "対中" — both "tai...", different kanji), it's still recognized. When
  this happens you'll see a note in the log flagging that a value was
  recovered this way — worth a quick glance to confirm it got it right.
- **Hum filter for noisy sites**: before each clip goes to Whisper, a
  high-pass filter removes low-frequency rumble and electrical mains hum
  (common near transformers/heavy machinery — 50/60Hz and its
  harmonics), and the clip is normalized so quiet speech over a loud
  background isn't lost.
- **No spectral noise reduction** (it used to run too). Measured on the
  noisy field-test recording, its artifacts hurt Whisper more than the
  noise did. To switch it back on, add `"noise_reduction": true` to
  `app_settings.json`.

**Measured** on the 48-second field-test recording (`large-v3` on the
GPU, scored by `tools/accuracy_test.py` against the spoken script):

| | characters wrong | spreadsheet fields right |
|---|---|---|
| previous settings (noise reduction, word list only) | 7.1% | 6 / 8 |
| current settings (hum filter only, sentence + word list) | 1.8% | 8 / 8 |

To check settings against your own recordings, put a recording in the
app folder and run `venv\Scripts\python tools\accuracy_test.py`
(`--reference script.txt` for a recording other than the field test). It
compares ten setting combinations and the app's current behaviour.

### Speech Settings

Click **"Speech Settings..."** to tune recognition without touching any
code — changes take effect immediately (the model reloads in the
background, so there's a short pause after saving):

- **Model size**: `tiny` / `base` / `small` / `medium` (default) /
  `large-v3-turbo` / `large-v3`. Bigger models are meaningfully more accurate — especially
  on noisy audio and technical vocabulary — but slower per clip.
  `medium` is a good default balance; if accuracy is still not good
  enough and you can tolerate a longer pause after each utterance, try
  `large-v3`. If you need faster responses and are willing to trade some
  accuracy, try `small`.
- **Filter low-frequency hum before transcribing**: the hum filter and
  level adjustment described above. On by default; it made no
  difference either way on the field-test recording, so it is harmless
  to leave on.
- **Trim silence with voice-activity detection**: Whisper's built-in VAD.
  Generally helpful, but since push-to-talk already bounds each clip to
  when you're holding the hotkey, it's optional — try turning it OFF if
  words at the very start or end of what you say keep getting cut off.
- **Use the NVIDIA graphics card (GPU)**: see the next section.

### Making recognition faster

The log shows how long every clip took ("Recognized 12.0s of audio in
9.4s"), and what the model is running on when it loads, so you can see
what each of these does on your own PC and recordings.

- **CPU threads — automatic.** The speech engine uses only 4 threads
  unless told otherwise, however many cores the PC has. The app now
  gives it about one per physical core (4 to 8). Same model, same
  output, no setting to change. To pick the number yourself, add
  `"cpu_threads": 6` (for example) to `app_settings.json`.
- **NVIDIA GPU — the way to keep `large-v3` and make it fast.** The same
  model runs many times faster on an NVIDIA graphics card. Tick **"Use
  the NVIDIA graphics card (GPU)"** in Speech Settings. It needs two
  NVIDIA libraries that aren't installed by default (about 1.3 GB to
  download); with the app closed, run this once in the app's folder:

  ```
  venv\Scripts\pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
  ```

  The app checks the card, its driver and those libraries before using
  the GPU. If anything is missing it stays on the CPU and the log says
  what is missing; if the PC has an NVIDIA card and the option is off,
  the log points that out. Should starting on the GPU ever close the
  app outright, the option is switched off automatically on the next
  start.
- **`large-v3-turbo` — faster on any PC, slightly less accurate.** This
  is `large-v3` with its decoder cut from 32 layers to 4. It is several
  times faster than `large-v3` and normally more accurate than
  `medium`, but it is not identical to `large-v3` — compare the two on
  one of your own noisy recordings before relying on it. It is
  downloaded (about 1.6 GB) the first time you select it.

### Other things worth trying

- Keep keywords short and distinct from each other, and avoid keywords
  that could appear as a substring of a number word or another keyword.
- Speak keyword → number → next keyword → number, in one held breath, and
  it'll split them correctly (it looks for the *next* keyword to know
  where one value ends and the next begins).
- Numbers spoken as plain digit-sounding speech ("ナナジュウニ" style) are
  generally transcribed more reliably by Whisper than long kanji chains
  for big numbers — for typical measurement-style values (weights, temps,
  counts) this isn't usually an issue.
- The phonetic fuzzy fallback only kicks in when *no* exact keyword is
  found at all, and only recovers one keyword per utterance — it's a
  safety net for otherwise-lost utterances, not a replacement for
  accurate speech. If it's firing constantly, that's a sign to bump the
  model size rather than rely on it.
- At a genuinely loud site, a directional or close-talk/headset mic will
  usually help more than any software setting — the cleanup pipeline
  reduces steady background noise, but it can't fully recover speech
  that's badly buried under it at the microphone itself.

## Troubleshooting

| what you see | what to do |
|---|---|
| `python` is "not recognized" | Python wasn't added to PATH. Use `py -3.12` instead of `python`, or reinstall Python with "Add python.exe to PATH" ticked. |
| `pip install` fails building numpy or scipy | Python is too new (3.13+). Install Python 3.12, delete the `venv` folder and repeat step 3. |
| "running scripts is disabled on this system" | You tried to activate the environment. Not needed: run `venv\Scripts\python main.py` (or `start.bat`). |
| `start.bat` says the app is not installed | Step 3 wasn't run in this folder (there's no `venv` folder next to `main.py`). |
| The hotkey does nothing | Start the app as Administrator (right-click `start.bat`). Or use "● Start session", which needs no hotkey. |
| "The Hub could not be reached" / the model doesn't download | No internet (or a proxy blocks huggingface.co) on first use of that model. Connect and choose the model again, or copy `%USERPROFILE%\.cache\huggingface` from a PC that has it. The app keeps working with the model it already had. |
| The GPU option is ticked but the log says the CPU is used | The log names what's missing: run the command in step 4, or update the NVIDIA driver. |
| Recognition is very slow | See "Making recognition faster": the GPU, or `large-v3-turbo` / `medium` on a PC without one. The log shows how long each clip took. |
| Whole sentences go missing in a session | Microphone settings (step 7): turn off noise suppression / audio enhancements, use an external microphone. As a last resort, `"fill_silence": true` in `app_settings.json` (experimental) helps with microphones that mute every gap. |
| Every value lands in the current row, rows aren't found by serial, words don't appear in text columns | The sheet has no keyword settings. Open "Configure Keywords...": tick **ID column** for the serial number, **Text column** for word columns, and fill in **Expected values** (see "Filling in words"). |
| Wrong serial letters (DR instead of TR) | Put the serial letters (`TR` or `TR-`) in the serial column's **Expected values**. |
| "Ollama (the local LLM) is not running" | Install Ollama for Windows and start it (step 4b); it should show in the system tray. |
| "The LLM … hasn't been downloaded yet" | Run `ollama pull qwen3.5:9b` once (step 4b). |
| "Writing Word files needs the python-docx package" | Run `venv\Scripts\pip install -r requirements.txt` with the app closed. |
| The window lags when dragged | Make it smaller (see "Known limitations"). |

The log (middle of the window) says what was heard, what was written
and why something wasn't — it's the first place to look.

## Known limitations

- This is a **desktop app** (Tkinter), not a web app — it needs a
  microphone and runs locally on Windows. The UI uses the Sun Valley
  theme (`sv-ttk`) for a modern Windows 11 look; if that package isn't
  installed the app still runs, just with the classic Tk appearance.
- **Expected range and expected values only apply going forward** —
  setting a range or value list doesn't retroactively check data already
  in the sheet. Run through older rows manually if you want to catch
  anything that predates the setting.
- **Editing a cell directly bypasses ID-column row lookup** — typing a
  new value into a serial-number or date cell just changes that cell; it
  doesn't search for or merge with another row that might already use
  that ID. If you need that kind of merge, do it through voice/ID lookup
  instead of a direct edit.
- **Importing a recording auto-creates new ID rows without asking** —
  unlike live push-to-talk, which pops up a confirmation each time. This
  is intentional (so a long recording doesn't require babysitting a
  popup for every entry), but it means a misheard ID could create an
  unwanted row silently. Always review the log and the sheet after an
  import — the log lists every row it created or matched, and "Undo"
  only reverses the very last value, so fixing anything further back
  means editing the cell directly.
- **Entry splitting in an imported recording is pause-based** — say your
  entries with a clear, deliberate short pause between them (similar to
  releasing the hotkey). Entries said with no pause between them may get
  merged into one, and a long pause mid-entry (trailing off mid-sentence)
  could split one entry into two.
- **A very large window drags sluggishly.** Tk (the GUI toolkit) gets
  slower to move a window the bigger it is — the theme and text size
  hardly matter. The app therefore opens just big enough for its
  contents and then remembers the size you leave it at; if you enlarge
  it a lot and dragging starts to lag, make it smaller again (or
  maximize it, which avoids dragging altogether).
  `tools/window_drag_test.py` measures this on a given PC.
- The `keyboard` library's global hotkey hook works best run as
  Administrator on Windows; without it, the hotkey may only work while the
  app window is focused.
- Whisper's number transcription is very good but not perfect — the
  "undo" voice command and the visible transcript box are there so you can
  catch and fix mistakes quickly.
- Kanji-numeral parsing supports up to 万 (ten-thousands) and simple
  decimals via 点 — unusual constructions (fractions like 半分, or numbers
  above 億) aren't handled.
- Keyword matching is plain substring search (no word-boundary check,
  since Japanese has no spaces) — pick keywords unlikely to appear inside
  unrelated words.
- ID-column date matching assumes the current year if you don't say one
  ("7月3日" → this year's July 3rd) — say the year explicitly
  (2026年7月3日) if you're logging past or future dates.
- **The letters of a serial number are the least reliable thing Whisper
  hears** on a noisy recording. The app keeps them as heard ("DR90524")
  and can still find the right existing row by its digits, but when a
  *new* row is created the misheard letters go into the sheet as they
  are — check the ID of any row created from a recording. Digits-only
  matching needs at least 3 digits and exactly one candidate row.
- A purely numeric serial with leading zeros ("00123") is stored as the
  number 123.
- **Keyword settings live in the `.voice_config.json` next to each
  `.xlsx`.** A copy, a renamed file or next month's sheet has no such
  file — but if its columns are the same as a workbook you've set up
  before, the app takes the settings last saved for those columns (kept
  in `column_settings.json` next to `main.py`) and says so in the log.
  A workbook with new columns and no settings asks to set them up when
  it's opened: until then every column is a number column and no row can
  be found by its ID.
- Vocabulary-hint priming (see above) is capped to a short prompt to stay
  safely within Whisper's internal context limit — a long list of
  keywords won't all make it into every single prompt, but your most
  recently configured keywords are prioritized first.

## Checking that nothing broke

After changing any of the parsing code, run:

```
venv\Scripts\python tests\field_test.py
```

It replays a real field test — one inspection record spoken at a noisy
site, as transcribed by six Whisper model sizes, mistakes included —
through the app's actual parsing and row logic against a temporary
workbook, and checks what ends up in each cell. It also runs every
module's built-in checks. It needs no microphone, speech model or
window and takes a few seconds; the last line reads "111 of 111 checks
passed" (the count grows as checks are added) when all is well. A
`[FAIL]` line shows what was expected and what happened instead.

It does not test speech recognition itself, audio cleanup, the recording
splitter or the GUI — those still need a real recording.

## Files

- `start.bat` — double-click to start the app (after Setup)
- `setup_ubuntu.sh` / `start.sh` — install and start on Ubuntu (see Setup (Ubuntu))
- `platform_support.py` — the few things done differently on Windows and Linux (fonts, scaling, opening files, beeps, whether push-to-talk exists)
- `linux_audio.py` — microphones on Linux, through PipeWire/PulseAudio (`pactl`/`parec`), Bluetooth earphones included
- `requirements.txt` — the Python packages Setup installs
- `samples/` — a ready-made transformer inspection sheet with its
  settings; practice scripts with their expected results: one reader
  (`practice_script`), two speakers (`speaker_test_script`), and a whole
  witness test with discussion for sheet, speakers and minutes at once
  (`witness_test_script`)
- `tests/field_test.py` — regression check built from real field-test
  transcripts (see "Checking that nothing broke")
- `main.py` — GUI app, entry point
- `recorder.py` — push-to-talk microphone capture
- `audio_file_loader.py` — decodes an imported recording (wav/mp3/m4a)
  for the "Import Recording" feature
- `audio_segmenter.py` — splits a long recording into individual entries
  by detecting pauses between them
- `audio_preprocess.py` — noise cleanup (hum filter, spectral noise
  reduction, normalization) applied before transcription
- `transcriber.py` — offline speech-to-text (faster-whisper, Japanese)
- `session_recorder.py` — hands-free session: continuous listening,
  cutting entries at pauses as they come in, backup WAV
- `minutes/` — witness-test minutes with a local LLM (Ollama), from
  the LR-system minutes project: prompts, topic merging and the Word
  layout unchanged, the pipeline made synchronous
- `speaker_detector.py` — tells our side (Bluetooth earphone wearer)
  from the client; from the LR-system minutes project
- `session_review.py` — the session transcript file and the review
  window
- `tools/accuracy_test.py` — compares recognition settings on your own
  recordings against what was actually said
- `tools/window_drag_test.py` — diagnostic that finds what makes dragging
  the window lag on a given PC
- `compute_device.py` — picks CPU threads, checks whether an NVIDIA GPU
  is safe to use, and maps newer model names
- `keyword_matcher.py` — matches spoken keywords to Excel columns, plus a
  phonetic fuzzy-matching fallback for mishearings
- `phonetics.py` — shared hiragana-reading/edit-distance helpers used by
  both keyword fuzzy-matching and expected-value matching
- `number_parser.py` — converts spoken/typed numbers (English & Japanese,
  including kanji numerals) to floats
- `identifier_parser.py` — parses ID-column values (serial numbers, text
  IDs, and Japanese/Western dates) for row lookup
- `text_parser.py` — generic fallback cleanup for "Text" columns (strips
  surrounding Japanese particles/copula filler)
- `expected_values.py` — matches a Text column's spoken value against a
  configured list of valid values (exact or phonetic), for columns with
  a known/limited vocabulary
- `presets.py` — built-in electrical-engineering vocabulary used to help
  Whisper recognize domain jargon
- `excel_manager.py` — reads/writes the target `.xlsx` file, including
  row lookup/creation by ID column(s)
- `i18n.py` — English/Japanese GUI text

---

<a name="日本語"></a>

# 音声 → エクセル入力（オフライン、Windows・Ubuntu、日本語／英語）

ホットキーを押しながら、列のキーワードと数値を話して、キーを離すだけ。その値が
Excelファイルの該当する列に入力されます。音声認識は
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) を使って
すべてお使いのパソコン上で動作します。クラウドとの通信は一切なく、モデルを
一度ダウンロードすれば、インターネットがなくても使えます。

**初めて使う方へ:** [セットアップ](#セットアップwindows) を順番に進めてください。
Python・アプリ・音声モデル・マイクの準備から、サンプルのシートでの練習まで
説明しています。Ubuntu の場合は [セットアップ（Ubuntu）](#セットアップubuntu) を
見てください。

## 仕組み

1. ホットキー（初期設定：バッククォート `` ` ``）を押しながら話します。例：
   *「体重七十二点五 体温三十七」*
2. キーを離します。アプリがローカルで文字起こしを行い、キーワード（体重、
   体温）を見つけて、`72.5` と `37` をそれぞれの列の **現在の行** に
   書き込みます。
3. **「次の行へ」** と言うと、新しい行に移動します。
4. **「取り消して」** と言うと、直前に入力した値を消去します（聞き間違いが
   あった場合に使います）。

一度の発話で複数の「キーワード＋数値」のペアを言うことができ、自動的に分割
されます。数値は漢数字（七十二）でもアラビア数字（72）でも認識され、点を
使った小数（七十二点五 = 72.5）や、マイナスを使った負の数（マイナス三 = -3）
にも対応しています。

### GUIの言語

ウィンドウ右上に English/日本語 の切り替えドロップダウンがあります。これで
すべてのボタン・ラベル・ログメッセージが即座に切り替わり、次回起動時にも選択
した言語が記憶されます。これは *音声* の言語（実際にマイクに向かって話す言語）
とは別のもので、音声の言語は `main.py` 内（`DEFAULT_LANGUAGE = "ja"`）で
日本語に固定されています。

### 変圧器試験・パワーエレクトロニクス向け

このアプリは、変圧器の点検データ入力に合わせて調整されています。

- **専門用語のプライミング**：ご自身で設定したキーワードに加えて、認識のたびに
  電気工学・変圧器試験でよく使う約60語の用語集が組み込みでヒントとして与えられ
  ます（ボルト/オーム/ヘルツ などの単位、巻線抵抗/絶縁抵抗/耐電圧試験/変圧比/
  励磁電流/温度上昇 などの試験項目、相・構造の用語、合格/不合格/正常/異常 などの
  判定語）。これにより、明示的に設定していない列や値でも、Whisper がこうした
  専門用語を正しく認識しやすくなります（用語を追加したい場合は `presets.py` の
  `EE_VOCABULARY` を参照）。
- **単位付きの数値は自動的に処理されます** — 話した数値に付いた単位語
  （100メガオーム、5ボルト、3キロボルト、マイナス10度）は、数値の周りの
  ノイズとして認識されるため、ご自身で単位を取り除く必要はありません。単位を
  付けて自然に数値を話すだけで大丈夫です。

### 範囲外の数値の検出

現実的な想定範囲がある数値列（例：絶縁抵抗は通常 50〜500MΩ）については、
「キーワード設定...」でその列の **「想定範囲」** を設定できます。最小値・最大値の
いずれか、または両方を指定します（どちらか片方を空欄にすると、その側に上限／
下限がないことになります）。話した値や手入力した値がこの範囲外だった場合でも、
値は保存されます（黙って拒否・破棄されることは決してありません）が、それを
知らせるログが表示されます。これはテキスト列の「想定値」機能と同じ「拒否せず
知らせる」という考え方です。数字の聞き間違いや小数点の位置ずれは、こうして
表面化することが多いので、主要な測定列には範囲を設定しておくとよいでしょう。

### セルを直接編集する

スプレッドシートのセルをダブルクリックすると、その場で編集できます。新しい値を
入力し、Enter で保存、Escape で取り消します。これはどの列タイプ（数値・
テキスト・ID）でも使え、音声入力が書き込んでいる「現在の行」には影響しないため、
録音を中断せずに以前の入力ミスを直せます。数値列は、音声入力と同じように想定
範囲（設定されている場合）に照らしてチェックされます。セルを空にする（すべての
文字を削除して Enter を押す）と、そのセルが空欄になります。

### IDで特定の行に移動する（シリアル番号・日付）

通常、値は「現在の行」に書き込まれ、「次の行へ」で行を進めます。しかし、ある列を
**ID列** として指定すると（「キーワード設定...」で。下記参照）、その列のキーワード
＋値を話したときの動作が変わります。値をただ保存するのではなく、アプリが既存の
行の中から一致するものを検索し、その発話の残りの部分をその行に対して書き込みます。
これにより、常に新しい行を追加するのではなく、既存のデータに戻って編集できます。

- **数値・テキストのID**（例：シリアル番号「シリアル百一」→ ID列がすでに 101 に
  なっている行を探す）にも、**日付**（例：「7月3日」→ 日付列がすでに今年の7月3日に
  なっている行を探す）にも対応します。
- 一致する行が見つかると、その行に切り替わり、他のキーワードとその値はそこに
  書き込まれます。別のIDを言うか「次の行へ」と言うまで、その行にとどまります。
- **一致する行が見つからない** 場合は、そのIDで新しい行を作成するかどうかを
  確認するポップアップが表示されます。「いいえ」を選ぶと何も書き込まれず、その
  発話全体（同じ息で言った他の値も含む）が破棄されるため、間違ったIDの下に
  中途半端に埋まった行ができてしまうことはありません。
- 複数の列をID列として指定できます（例：シリアル番号と日付の両方）。この場合、
  その発話で言及されたすべてのID値が同じ行に一致していることが、一致の条件と
  なります。
- **別々に発話したIDも同じ記録として扱います。** 「日付は10月5日」と言い、間を
  置いてから「製造番号はTR-90524です」と言うと、両方が入った1行になります。
  2つ目のIDは新しい行を始めるのではなく、1つ目で始まった行を補完します
  （または1つ目と合わせて検索されます）。
- **英字を含むシリアル番号はそのまま保持します。**「TR-90524」は数値の 90524
  ではなく `TR-90524` として保存されます（ハイフンのせいで −90524 になることも
  ありません）。行を検索するときは大文字・小文字、スペース、ハイフンの有無を
  区別しないため、「TR90524」と発話しても `TR-90524` のセルが見つかります。
  カタカナで書き起こされた英字（ティーアール90524）も英字として読み取ります。
- **英字が聞き間違えられても正しい行を見つけます。** 騒音下の録音では、
  シリアル番号の数字よりも英字のほうがはるかに聞き間違えられやすくなります
  （「TR-90524」が「DR90524」や「ER90524」になる）。完全に一致する行がなくても、
  同じ数字を持つ行がちょうど1つだけあれば、その行を候補にします。リアルタイム
  入力では使用するかどうかを確認するポップアップが表示され、録音の読み込み
  では自動的に使用されます。どちらの場合も、番号のみで照合したことがログに
  記録され、シート上のIDの表記は変更されません。
- **新しい行を作成するときの2つのチェック**（ログのみ。行は認識したまま作成
  されます）：今日から1年以上離れた日付（年の聞き間違い。例：2026 が 2016 に）
  と、その列の他の値すべてに共通する英字とは異なる英字で始まるシリアル番号。

### 1件の記録をまとめて話す

項目ごとにホットキーを離す必要はありません。リアルタイムでも録音でも、1件の
記録を普通の文章として続けて話すことができます。

> 記録を開始します。本日の日付は2026年10月5日、対象の製造番号はTR-90524
> です。まず、巻線抵抗は100です。続いて、絶縁抵抗も100です。…最終的な
> 判定は合格とします。最後に備考として、外装に微小なかすり傷があります。
> 記録を終了します。

これを支える仕組み：

- **「記録を開始します」「記録を終了します」は記録の開始・終了として認識され**、
  値の中には入りません（そうしないと、最後に話した備考が終了の言葉まで
  取り込んでしまいます）。
- **テキスト値の前置きは取り除かれます。**「備考として、…」「備考については…」
  は内容だけが保存されます。テキスト値の後に別のキーワードが続く場合、次の文の
  冒頭（「…。最後に」）も含めません。
- **キーワードが1つ聞き間違えられても、その項目は失われません。** 発話中の
  ほとんどのキーワードが認識され、1つだけ音の似た別の語になった場合
  （励磁電流 → 麗児電流、判定 → 犯定）、発音をもとに復元します。これは意図的に
  厳しくしてあります。発音が同じであること（長いキーワードは1音違いまで）が
  条件です。長い文には、キーワードに *近い* 普通の語がいくつも含まれるためです
  （安定 と 判定 など）。
- **値の中に含まれるキーワードも有効です。** 極性 そのものが聞き間違えられても
  減極性 が残っていれば（「特定は減極性である…」）、減極性 が保存されます。
- **保存されなかった内容は通知されます。** 最後に認識された値の後に文が続き、
  その中にキーワードが見つからない場合（多くは、キーワードが復元できないほど
  聞き間違えられた項目です）、黙って捨てるのではなく、その文をログに表示します。
- **1回の発話で複数台分を話しても、別々の行になります。** 長い間を置かずに
  話し続けた場合（アプリは1つの長い発話として受け取ります）、前の台の値が
  入った後に製造番号や日付が別の値で出てくると、新しい記録として扱います。
  値を言う前にIDを言い直した場合は、最初のIDが置き換えられるだけです。
- **文の途中での言い直し**：「いや」「じゃなくて」「訂正」「失礼」の後の値が
  採用されます（「0.45、じゃなくて0.46」→ 0.46）。
- **備考の中に測定項目名が入っていても大丈夫です**：「備考として、励磁電流と
  温度上昇が基準値を超えているため…」の項目名は備考の一部として扱われ、
  後ろに値が続く場合（「…判定は合格」）だけ新しい項目になります。短い値は
  末尾の「です」を除き（「正常です」→ 正常）、文章はそのまま残します。
- **音声コマンドは発話の途中でも順番どおりに実行されます。**「巻線抵抗は100
  です。次の行へ。巻線抵抗は200です。」は、1行を入力し、次の行へ移り、次の行を
  入力します。ただしコマンドは独立した句である必要があります。他の語の中に
  埋もれた 次の行（次の行程 や、崩れた認識結果）はコマンドとして扱われず、
  その旨がログに表示されます。

### 数値だけでなく言葉も入力する

初期状態では、すべての列は数値を想定しています。数値ではなく言葉や短い語句を
保存したい列 — ステータス（正常/異常）、名前、分類、メモなど — がある場合は、
「キーワード設定...」でその列を **テキスト列** として指定します。

**有効な値が既知で限られている列**（常に 合格/不合格/要再検査 のいずれかになる
判定列、常に 減極性/加極性 のいずれかになる極性列など）については、その列の
**「想定値」** にそれらをカンマ区切りで列挙します。すると、アプリは一般的な
ルールでフィラー（つなぎ言葉）を取り除こうとするのではなく、あなたの発話をその
リストと直接照合します — 聞き間違いに対する音（発音）による照合も含みます
（例：「減局性」は同じ発音なので「減極性」として認識されます）。この方法は
はるかに信頼性が高くなります。実際の発話には、どんな固定の除去リストでもカバー
しきれないほど多くのフィラーのパターン（というか、としては、みたいな、という
感じで...）がありますが、既知の語彙と照合すればこの問題を根本的に回避できます。
「判定としては非常に合格という感じです」と言っても、探しているのは 合格 なので、
フィラーごと正しく **合格** だけが保存されます。

発音による照合は、2つの値のどちらかを推測で選ぶことはしません。崩れた認識結果が
複数の想定値に同じくらい近い場合（例：「原極性」は 減極性 にも 加極性 にも同程度に
しか近くありません）、アプリはこれを *一致なし* として扱います。どちらかの値を
認識できたかのように書き込むのではなく、整形したテキストをそのまま保存し、確認を
促すログを表示します。すべての値に共通する断片（「極性」だけ）の場合も同様です。

**製造番号などのID列** では、「想定値」に製造番号の英字を入力します：`TR`
（ハイフン付きの TR-90525 で保存する場合は `TR-`。複数の種類がある場合はカンマ区切り）。
英字が1文字違って聞き取られた番号（DR90525、BR90525）や、英字なしで聞き取られた番号
（90525）は、その英字を付けて保存され、ログにその旨が表示されます。表記も想定値に
合わせて統一されます（`TR-` なら、Whisper がハイフンを省いても TR-90525 で保存）。また、聞き間違えた
番号が認識のヒントとして繰り返されることもなくなります（設定がないと、1台目が
DR90525 と聞き取られた場合、それ以降もすべて DR と聞き取られていました）。

**自由記述のテキスト**（メモ、名前など、有効な値の固定リストがないもの）の
場合は、「想定値」を空欄のままにします。するとアプリは一般的なクリーンアップに
フォールバックします。先頭の助詞（は/が/を など）と末尾の丁寧表現（です/でした/
だ など）があれば取り除くので、「は正常です」は「正常」になります。これは
以前と同じ動作ですが、今は主要な方法ではなく *フォールバック* です。列に想定値が
設定されていて、発話がそのいずれにも一致しなかった場合は、一般的なクリーンアップ
に切り替わったことを知らせるログが表示されるため、リストに不足している値を
追加すべきか、聞き間違いを直すべきかを判断できます。

シートの自由記述の列が1つだけ（備考など）の場合、ある台の他の値の後に、キーワードを
まったく含まない文が聞き取られると、その台の備考とみなして保存し、ログに注意を
表示します（「備考として、」が聞き取れなかった可能性が高いため）。台の途中（まだ
2つ以上の測定値が空のとき）に聞き取られた文は対象外です。

数値列とテキスト列は同じ発話の中に混在できます。例：
*「名前は田中さん 体重七十二点五 ステータスは正常です」* は、一度の発話で
名前=田中さん、体重=72.5、ステータス=正常 を正しく入力します。

テキスト列は、数値列と同じように完全一致／あいまい一致のキーワードで照合され
ます — 違いは、値がその後どう処理されるかだけです。（テキスト列は自動検出され
ません。日本語には「十分」のように文脈によって「10分」とも「充分」とも取れる
本当に曖昧なケースがあり、自動で推測すると時々誤動作するためです。列を明示的に
指定することでこれを回避します。）

関連して知っておくとよい修正点があります。列のキーワードがその列の値の一部に
なっている場合 — 極性 は 減極性/加極性（その2つの候補値）の中に文字どおり
含まれ、電圧 は 耐電圧試験 の中に含まれる、といった日本語の技術用語によくある
パターン — 以前はこの2回目の出現を新たなトリガーと誤認し、1つの項目を2つの
崩れた断片に分割してしまっていました。これは修正済みで、キーワード自身の値が
キーワードの繰り返しと誤認されることはなくなりました。

### ハンズフリーのセッション（ホットキーを押し続けなくてよい）

右下の **「● セッション開始」** をクリックして、そのまま話してください。
ホットキーは不要です。アプリは聞き取りを続け、間（約1.2秒。録音の読み込みと同じ
基準）で発話を区切り、聞き取りを続けたまま各発話をバックグラウンドで認識します。
**「■ セッション終了」** で終了します。制限時間（初期設定30分。音声認識設定で
変更可能）に達した場合も自動的に終了します。

長い間を置かずに話し続けた場合でも、発話は最長30秒で区切られます。区切る位置は
直前数秒のうちで最も適した短い切れ目なので、単語や数値の途中で切れることは
ありません。

**セッション中は、シートに何も書き込まれません。** 各発話は聞き取ったとおりに
ログに表示され、書き込まれる内容の短いプレビューと注意点が添えられます。例：

    [3:12] 製造番号はTR-90524です。巻線抵抗は100です   →  [製造番号=TR-90524]  巻線抵抗=100
    [3:20] えーと   →  （書き込みなし）

そのため、正しく聞き取れているかを現場で確認できます。セッションが終わると
**確認ウィンドウ** が開きます：

- すべての発話がチェックされた状態で、書き込む内容とともに並びます。黄色の行は
  確認が必要です（何も認識されなかった、または値があいまいなどの注意がある）
- ☑ をクリックするとその発話を除外できます。書き起こしをダブルクリックすると
  聞き間違いを修正でき、プレビューも更新されます（元の内容は一覧の下に表示）
- 行を選んで **▶ 再生** を押すと、その部分の録音を聞けます
- **適用** で、チェックした発話を話した順に書き込みます（録音の読み込みと同様に、
  新しい行は自動的に作成されます）。適用した行は灰色になり、二重には適用されません

**各セッションで保存されるもの**（スプレッドシートと同じ場所の `voice_sessions`
フォルダー）：

- バックアップ録音（`.wav`、30分で約 55 MB）
- 書き起こし（`.transcript.jsonl`）— すべての発話を聞き取ったまま、録音内の位置と
  ともに保存します。アプリがこのファイルを編集することはなく、確認ウィンドウでの
  修正も書き戻されません。

右下の **「書き起こしを確認...」** で、保存した書き起こしを同じ確認ウィンドウで
開けます。セッションを後から適用したり、キーワードや想定値を変更した後に、音声を
認識し直さずに再処理したりできます。

そのほか：各発話の後に短い音が鳴ります（書き込む内容があれば高い音、キーワードが
聞き取れなければ低い音。`app_settings.json` に `"session_beeps": false` を追加すると
オフ）。プッシュ・トゥ・トークは従来どおりで、すぐに書き込みます。セッション中は
ホットキーが無視されます。「録音を読み込み」も従来どおり、すぐに書き込みます。

### 自社側と相手方を聞き分ける（BTイヤホン）

立会試験では相手方も話しますが、その発言はシートに入れるべきではありません。
自社側の試験員が **マイク付きのBTイヤホン** を付けていれば、セッションで話者を
聞き分けられます：

1. イヤホンをヘッドセットとして接続します（Windows の設定 → サウンド →
   **「入力」** に表示される必要があります）。
2. **「音声認識設定...」** で、**「BTイヤホン」** にそのイヤホンを、**「マイク」**
   にPC内蔵（または外付け）のマイクを選びます（イヤホンではなく）。
3. いつもどおりセッションを開始します。話者を聞き分けていることがログに表示
   されます。

文字起こしするのは、全員の声が入るメインのマイクです。イヤホンのマイクは装着者の
口元にあるため、各文を誰が話したかの判定だけに使います：いつもの周囲の音より
ずっと大きければ装着者が話している（**自社側**）、そうでなければ **相手方** です。
閾値は声・イヤホン・部屋に合わせて自動で決まるため、調整は不要です。これは
LR-system（議事録システム）の話者判定です（`speaker_detector.py`。作者の許可を
得て移植）。

- シートに入力できるのは **自社側** の文だけです。相手方の文はログに
  「（相手方）」として表示され、確認ウィンドウでは灰色・チェックなしで表示
  されます。書き込まれることはありません。
- 各行に判定の根拠が表示されます：「［自社 82%］…」は、その文の発話の82%が
  装着者のものだったという意味です（30%を超えると自社側。`app_settings.json` に
  `"speaker_share": 0.2` のように書くと変更できます）。誰かが話している時間だけを
  数えるため（メインのマイクで判断）、間や Whisper の文の終わりのずれが装着者に
  不利になりません。2人でのテストでは、自社側が62〜97%、相手方が0〜17%でした。
  30%に近い値は判定がきわどいので、確認してください。
- Whisper が2人の言葉を1つにまとめた場合は、文ごと（。？！ または Whisper の単語の
  時刻で間がある所）に分け、文ごとに話者を決めます。単語の時刻は粗いため、文の途中で
  分けることはしません。話者が変わるごとに確認ウィンドウの別の行になるため、相手方の
  発言をはさんだ自社側の文どうしがつながることはありません（単語の時刻を使うため、
  この場合は認識が少し遅くなります）。
- イヤホンの音声の時刻は、イヤホン自身のサンプル数ではなく、音声が届いた時刻
  から決めます。最初のテストでは Bluetooth の音声が0.3%少なく届いており、
  そのままでは1時間で11秒ずれるところでした。
- 書き起こしファイルには全ての文が話者付きで残り、イヤホンの音声もセッションの
  録音の隣（`…_bt.wav`）に保存されるため、後で議事録にも使えます。
- **値を読み上げる自社側の人は全員イヤホンを付けてください** — 付けていない人は
  相手方として扱われます。同様に、*相手方* が言った判定（「変圧比試験は合格と
  します」）は入力されません。
- セッション開始から30秒の時点で、イヤホンに周囲の雑音より大きな音が入って
  いなければログで知らせます（ヘッドセットとして接続されていない、ミュート、
  または装着者がまだ話していない）。
- プッシュ・トゥ・トークと「録音を読み込み」はイヤホンを使いません。これまで
  どおり動作します。
- **セッションの再処理。** セッションのバックアップ録音（隣に `…_bt.wav` がある
  `voice_sessions\….wav`）を「録音を読み込み...」で選ぶと、*セッションとして*
  もう一度処理するかを尋ねます：発話に区切り、認識し、現在の方法で話者を聞き分けて、
  確認ウィンドウを開きます。新しい書き起こし（`…_reprocessed.transcript.jsonl`）を
  作成し、元の書き起こしは残します。話者判定が改良されたときや、修正した書き起こしで
  議事録を作り直したいときに使います。このために、セッションはイヤホンの時刻情報
  （`…_bt.timing.json`）も保存します。

### 立会試験の議事録

BTイヤホンを使って録音したセッションの後、**「議事録を作成...」**（右下）で
試験の議事録を Word ファイルとして作成できます。相手方との協議事項、双方の
要望・回答、状態（合意済み／継続協議／保留）、合意した対応事項（担当・期限）を
まとめます。LR-system（議事録システム）の方法を作者の許可を得て移植したもので
（`minutes/`）、ローカルのLLMが話者付きの書き起こしを2段階で読み取ります。
データがPCの外に出ることはありません。

1. **「議事録を作成...」** を押し、セッションの書き起こし（シートの隣の
   `voice_sessions\….transcript.jsonl`）を選びます。
2. 見出しの情報を入力します：試験名、場所、日時（セッションの日付）、双方の
   参加者（次回のために記憶されます）。
3. **「議事録を作成」** を押します。30分の試験で数分かかり、状態表示に進み具合が
   出ます。LLMが動いている間は音声認識モデルをグラフィックカードから外し
   （8GBのカードには両方は載りません）、終わったら読み込み直すため、その間は
   セッションとプッシュ・トゥ・トークは使えません。
4. 議事録はシートの隣に `議事録_<セッション名>.docx` として保存され、開くか
   どうかを尋ねられます。

シートを開いている場合、議事録の最初に **試験結果** の表が付きます。セッションで
製造番号が読み上げられた台の値を、シートからそのまま載せます（AIが言い換えたもの
ではなく、正確な値です）。そのうえで、協議事項には読み上げた値すべてではなく、
相手方とのやり取りだけをまとめるようAIに指示します。それでもAIが挙げた、相手方の
発言がない（合意済みの）項目は外し、その件数をログに表示します。

**Windows 版の Ollama** とモデルが必要です（セットアップの手順4bを参照）。
イヤホンなしで録音したセッションも使えますが、誰が話したかがわからないため
精度が下がります。LLMは話された内容をまとめるものなので、送付する前に議事録を
必ず読んで確認してください。モデルなどのLLMの設定は、`app_settings.json` に
`"minutes": {"model": "qwen3.5:9b"}` のように書いて変更できます。

### 録音全体の読み込み（リアルタイムのプッシュ・トゥ・トークだけでなく）

現場を歩きながらスマートフォンやレコーダーで点検作業全体を録音し（多くの項目を
続けて話す）、机に戻ってから処理したい場合は、**「録音を読み込み...」** を
クリックしてファイル（`.wav`、`.mp3`、`.m4a`）を選びます。

処理の流れ：

1. ファイルは自動的にデコード・リサンプリングされます（ffmpeg のインストールや
   追加設定は不要です — 音声モデルに同梱されているデコーダーを再利用します）。
2. 録音は、項目間の間（ポーズ）に基づいて自動的に個々の項目に分割されます
   （おおよそ1.2秒の間が区切りとみなされます — ホットキーを離して押し直すのと
   同じように、項目と項目の間に意図的な短い間を置いて話してください）。
   そのような間がないまま28秒を超える部分（原稿を続けて読み上げた場合など）は、
   文と文の間の短い切れ目で分割されます。Whisperは30秒単位で聞き取るため、
   長い部分をそのまま渡すと、つなぎ目で文がまるごと抜け落ちることがありました。
3. 各項目は、リアルタイムのプッシュ・トゥ・トークと **まったく同じパイプライン**
   で文字起こしされ適用されます — 同じキーワード照合、同じ数値/テキスト/IDの
   解析、同じノイズ除去と語彙プライミングです。項目の中で、誰かが話しているのに
   Whisperが2.5秒以上何も書かなかった部分があれば（2人のテストで1か所まるごと
   抜けました）、その部分だけをもう一度文字起こしします。
4. 録音の途中でも音声コマンドが使えます — 項目の間に **「次の行へ」** と言えば、
   ライブで「新しい行」をクリックするのと同じように新しい行に移動します。
5. これは無人で実行されるため、一致する行が見つからないID列の検索は、項目ごとに
   確認を出す（毎回確認するリアルタイムのプッシュ・トゥ・トークとは異なり）のでは
   なく **自動的に作成** されます。この方法で作成・一致したすべての行はログに
   記録されるので、後で何が起きたかを確認できます。
6. 完了すると、適用された項目とスキップされた項目の数を示すサマリー行が表示され
   ます（例：Whisper が何の単語も取れなかったセグメントや、認識できるキーワードが
   なかったセグメント）。ライブ入力をまとめて行った後と同じように、後でログと
   シートを確認してください。

長い録音の処理には時間がかかることがあります（おおよそ録音の長さと、音声認識
設定で選んだモデルサイズに比例します）。バックグラウンドで実行されるためアプリは
反応し続けますが、長い作業では即座ではなく相応の時間がかかると考えてください。

## セットアップ（Windows）

### 必要なもの

- **Windows 10 または 11**（64ビット）。
- **Python 3.10、3.11、3.12 のいずれか** — 3.12 を推奨します。3.13 以降は
  *使えません*：固定バージョンのパッケージの一部（numpy 1.26、scipy 1.13）に
  3.13 用のビルドがなく、インストールに失敗します。
- **約6GBの空き容量**：パッケージに約1GB、音声モデル1つにつき1.5〜3GB、
  GPU用ライブラリ（任意）にさらに1.3GB。
- **マイク。** ヘッドセットか外付けのUSBマイクを強く推奨します。現場テストでは、
  ノートPC内蔵マイクでは文がまるごと抜け落ちましたが、外付けマイクでは
  文字の97〜98%が正しく認識されました。
- **インターネット接続（最初の1回だけ）**：パッケージのインストールと音声モデルの
  ダウンロードに使います。その後は完全にオフラインで動作します。
- *任意:* **NVIDIA のグラフィックカード**（GeForce/RTX/Quadro）と最新のドライバー
  — 最も精度の高い `large-v3` が数倍速く動きます（「認識を速くする」を参照）。

### 1. アプリを入手する

git でクローンするか：

```
git clone https://github.com/TAKA-MEER/lr-demo.git
```

GitHub のページから **Code → Download ZIP** でダウンロードして展開します。
書き込みできる場所（`Program Files` ではなく `ドキュメント` など）に置いて
ください。以下では、`main.py` が入っているフォルダを「アプリのフォルダ」と
呼びます。

### 2. Python をインストールする

<https://www.python.org/downloads/windows/> から Python 3.12 をダウンロードして
インストーラーを実行します。最初の画面で **「Add python.exe to PATH」** に
チェックを入れてから「Install Now」をクリックします（ウィンドウ表示に必要な Tk
も一緒にインストールされます）。確認するには、新しく PowerShell を開いて次を
実行します：

```
python --version
```

`Python 3.12.x` と表示されれば OK です。（コマンドが見つからないと表示された
場合は PATH のチェックが漏れています。たいてい `py -3.12 --version` は使える
ので、次の手順の `python` を `py -3.12` に置き換えてください。）

### 3. アプリのパッケージをインストールする

**アプリのフォルダで** PowerShell を開き（エクスプローラーでフォルダを開き、
アドレスバーに `powershell` と入力して Enter）、次の3つのコマンドを1つずつ
実行します：

```
python -m venv venv
venv\Scripts\python -m pip install --upgrade pip
venv\Scripts\pip install -r requirements.txt
```

1つ目で、アプリ専用の Python 環境を `venv` フォルダに作ります（PC の他の
ソフトとぶつからないようにするため）。3つ目でパッケージをダウンロードします
（数分かかります）。環境を「有効化（activate）」する必要はありません — この
README のコマンドはすべて `venv\Scripts\python` を直接呼び出すので、
PowerShell の「このシステムではスクリプトの実行が無効になっている」エラーも
起きません。

`sounddevice` に追加のオーディオドライバーは不要で（PortAudio が同梱されて
います）、録音の読み込みに ffmpeg も不要です（音声認識エンジンにデコーダーが
同梱されています）。

### 4. 任意: NVIDIA のグラフィックカードを使う

アプリを閉じた状態で、アプリのフォルダで次を1回だけ実行します（約1.3GB）：

```
venv\Scripts\pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
```

カードのドライバーが CUDA 12 に対応している必要があります（2023年以降の
ドライバーなら対応しています。不明な場合は nvidia.com から更新してください）。
その後、「音声認識設定...」で **「NVIDIA グラフィックカード（GPU）があれば
使用する」** にチェックを入れます。アプリは使用前にカード・ドライバー・
ライブラリを確認し、足りないものがあればログに表示します。

### 4b. 任意: ローカルLLMで議事録を作成する（Ollama）

「議事録を作成...」（立会試験の議事録）を使う場合だけ必要です。8GB以上の
NVIDIA のグラフィックカードが必要です。

1. <https://ollama.com/download> から **Windows 版の Ollama** をインストール
   します（通常のインストーラーで、Docker は不要です）。自動で起動し、
   タスクトレイに常駐します。
2. PowerShell で、モデルを1回だけダウンロードします（約6.6GB）：
   ```
   ollama pull qwen3.5:9b
   ```
3. この機能より前にアプリをインストールした場合は、パッケージを更新します
   （Word ファイル用の `python-docx` が追加されます）：
   ```
   venv\Scripts\pip install -r requirements.txt
   ```

### 5. アプリを起動する

アプリのフォルダの **`start.bat`** をダブルクリックするか、次を実行します：

```
venv\Scripts\python main.py
```

プッシュ・トゥ・トークのホットキーをどの画面からでも受け付けるには、アプリを
**管理者として** 実行する必要があります — `start.bat` を右クリック →
「管理者として実行」。そうしないと、アプリのウィンドウが前面にあるときしか
ホットキーが効かないことがあります。（ハンズフリーのセッションと録音の
読み込みはホットキーを使いません。）

### 6. 初回起動: 音声モデル

初回起動時に Hugging Face から音声モデルがダウンロードされます — 準備が
できるまで、状態表示は「音声認識モデルを読み込み中（初回はダウンロードが
発生します）...」のようになります。初期設定の `medium` は約1.5GBです。
モデルは `%USERPROFILE%\.cache\huggingface` に保存され、以後はオフラインで
動作します。

モデルは **「音声認識設定...」** で選びます（各サイズは初めて選んだときに
ダウンロードされます）：

| PC | モデル |
|---|---|
| NVIDIA のグラフィックカードあり（手順4済み） | `large-v3` — 最も高精度。ここに載せた現場テストの結果はすべてこれ |
| NVIDIA なし、比較的新しく高速な CPU | `large-v3-turbo` — `large-v3` に近い精度で数倍速い |
| NVIDIA なし、古い・遅い PC | `medium`（初期設定） |

インターネットのない PC では、他の PC でダウンロードしたモデルを使えます：
アプリがモデルをダウンロード済みの PC から `%USERPROFILE%\.cache\huggingface`
フォルダをコピーしてください。ダウンロードに失敗した場合、アプリはそれまでの
モデルを使い続け、理由をログに表示します。

### 7. マイクを設定する

- **マイクへのアクセスを許可する**：Windows の設定 → プライバシーとセキュリティ
  （Windows 10 では「プライバシー」）→ マイク →「デスクトップ アプリがマイクに
  アクセスできるようにする」をオン。
- アプリは **Windows の既定の録音デバイス** から録音します — 設定 → システム →
  サウンド →「入力」で使うマイクを選ぶか、アプリの **「音声認識設定...」→「マイク」**
  で選んでください。BTイヤホンを使う立会試験については「自社側と相手方を聞き分ける」
  を参照してください。
- そのマイクのプロパティ（同じ画面）で、**入力音量を80%前後** にし、
  「オーディオの機能強化」「音声の明瞭化（Voice clarity）」・ノイズ抑制を
  **オフ** にします（Realtek、NVIDIA Broadcast などのツールが入っている場合は
  そちらも）。これらは通話向けの機能で、言葉と言葉の間を無音にしてしまうため、
  Whisper が単語や文をまるごと聞き逃します。
- マイクから15〜30cm の距離で話し、「次の行へ」のあとは少し（1秒ほど）間を
  置いてください。少しゆっくり読むのも効果があります：これまでで最も良い結果
  （98%）は、ゆっくりはっきり読んだときのものです。

### 8. サンプルのシートで試す

`samples` フォルダに、変圧器検査用のシートが用意されています：

- `sample_transformer_inspection.xlsx` とその設定ファイル
  `sample_transformer_inspection.xlsx.voice_config.json` — 製造番号がID列
  （英字は `TR-`）、極性・判定・備考が有効な値を設定した文字列の列、
  それ以外は数値の列です。
- `practice_script.txt` — 読み上げ用の3台分の検査報告、
  `practice_script_expected.txt` — 読み上げ後にシートに入るべき値。

サンプルファイルを **2つとも**（`.xlsx` とその `.voice_config.json`。名前は
変えずに）自分のフォルダにコピーし、**「エクセルファイルを開く...」** で
コピーを開きます。**「● セッション開始」** を押して原稿を読み上げ、
**「■ セッション終了」** を押したら、確認ウィンドウで **「チェックした発話を
適用」** をクリックし、シートを `practice_script_expected.txt` と比べて
ください。

### 新しいバージョンに更新する

アプリのフォルダで新しいファイルを取得し（`git pull`、または ZIP を再び
ダウンロードして古いフォルダに上書きコピー。`venv`・設定・シートはそのまま
残ります）、パッケージが変わった場合に備えて
`venv\Scripts\pip install -r requirements.txt` をもう一度実行してください。

## セットアップ（Ubuntu）

ROS 2 と同じ Ubuntu の PC（Ubuntu 22.04 または 24.04、デスクトップ版）で
アプリを動かすための手順です。シート、キーワード、録音の読み込み、確認ウィンドウ、
BTイヤホン、議事録は Windows と同じように使えます。**ただしプッシュ・トゥ・トーク
はありません**。Ubuntu では **「● セッション開始」** で話してください
（「ハンズフリーのセッション」を参照）。Linux でシステム全体のホットキーを使うには
root 権限が必要で、Ubuntu 標準の Wayland ではキー入力を検出できないため、
Ubuntu ではホットキーを表示しません。

1. **アプリを入手する** — リポジトリを `git clone` するか、フォルダをコピー
   します（`venv` は除く。PC ごとに作ります）。
2. **インストールする** — アプリのフォルダでターミナルを開いて次を実行します：
   ```
   bash setup_ubuntu.sh
   ```
   必要なシステムパッケージ（パスワードを聞かれます）、`venv/`、Python の
   パッケージをまとめてインストールします。Ubuntu 標準の Python
   （22.04 は 3.10、24.04 は 3.12）で動きます。何度実行しても問題ありません。
   アプリを更新したあとにも実行してください。
3. *任意:* **NVIDIA の GPU** — ドライバーを一度インストールし
   （`sudo ubuntu-drivers install` のあと再起動。`nvidia-smi` でカードが表示
   されれば OK）、`bash setup_ubuntu.sh --gpu` を実行して、音声認識設定で
   **「NVIDIA グラフィックカード（GPU）があれば使用する」** にチェックを入れます。
4. *任意:* **議事録（Ollama）** —
   `curl -fsSL https://ollama.com/install.sh | sh`（以後サービスとして常駐）、
   続けて `ollama pull qwen3.5:9b`。
5. **起動する** — アプリのフォルダで `bash start.sh`。初回は Windows と同じく
   音声モデルをダウンロードします（保存先は `~/.cache/huggingface`）。
6. **マイク** — 音声認識設定には、Ubuntu の「設定 → サウンド」と同じ名前で
   表示されます。BTイヤホンは先に「設定 → Bluetooth」でペアリングしてください。
   音楽用に接続中でも一覧に出て、セッション開始時にヘッドセット（通話）モードに
   切り替わります。そのあいだ音質は通話品質に下がりますが、BT マイクでは
   普通のことです。マイクの名前は Windows と Ubuntu で違うので、PC ごとに選び
   直してください（`app_settings.json` はプロジェクトではなく PC ごとの設定です）。
7. **文字が小さすぎる・大きすぎる場合** — ウィンドウは Ubuntu の文字の拡大率
   （設定 → アクセシビリティ → 大きな文字、またはディスプレイの拡大率）に
   合わせます。自分で決めるには、`main.py` の隣の `app_settings.json` に
   例えば `"ui_scale": 1.5` を追加してください。

## 使い方

1. **「エクセルファイルを開く...」** をクリックして `.xlsx` を選びます。まったく
   新しいファイルの場合は、列名を一度だけ入力するよう求められます（日本語で
   構いません。例：体重、体温、心拍数）。
2. **「キーワード設定...」** をクリックして、どの発話語が各列のトリガーになるかを
   確認・編集します（初期設定は列名そのもの — 例：列「体重」の初期トリガー語は
   「体重」）。別名をカンマ区切りで追加できます。例：`体重, たいじゅう, 重さ`。
   日本語は単語間にスペースがないため、無関係な単語の中に偶然一致しないよう、
   キーワードは短く、他と区別できるものにしてください。現在の行に入力するのでは
   なく、行の検索／作成に使うべき列（シリアル番号、日付など）には **「ID列」** の
   チェックを、数値ではなく言葉を入れる列には **「文字列」** のチェックを入れ、
   決まった値しか入らない列には **「想定される値」** を入力します（「数値だけで
   なく言葉も入力する」を参照）。設定のないブックを開くと、設定するかどうかを
   尋ねられます。列が多い場合、リストはスクロールします — 「保存」ボタンは
   どれだけスクロールしてもウィンドウ下部の固定フッターに残ります。
3. 必要に応じて **「ホットキー設定...」** をクリックして、プッシュ・トゥ・トークの
   キーを変更します（バッククォートを使いたくない場合は `f9` など）。
4. ホットキーを押しながら話し、キーを離します。文字起こしのボックスとグリッドが
   更新されるのを確認してください。ファイルは値を入力するたびにディスクに保存
   されるため、いつアプリを閉じてもデータが失われることはありません。
5. または、リアルタイムのプッシュ・トゥ・トークの代わりに、**「録音を読み込み...」**
   をクリックして、別の場所で録音した `.wav`/`.mp3`/`.m4a` ファイルを処理します —
   詳しくは上の「録音全体の読み込み」を参照してください。

設定ファイル `yourfile.xlsx.voice_config.json` がスプレッドシートの隣に作成され、
キーワード・ID列／文字列の列・想定される値・ホットキーが保存されるため、次回同じ
ファイルを開くときに設定し直す必要はありません — **シートをコピー・移動する
ときは、このファイルも `.xlsx` の隣に一緒に置いてください**。列がまったく同じ
別のブックは、その列に対して最後に保存された設定で始まります。`app_settings.json`
（`main.py` の隣）は、GUI の言語、音声認識設定、ウィンドウの大きさを記憶します。

## 精度の調整

聞き間違いを減らすために、いくつかの処理が自動的に行われます。

- **各クリップの前に2種類のヒント**：Whisper は音声の前に示された文章の書き方を
  まねるため、次の2つを与えます。
  - 開いているシートから作る **例文** — 今日の日付、最新の製造番号と値、各列の
    有効な値（「本日の日付は2026年10月16日。製造番号はTR-90523です。巻線抵抗は
    120です。極性は減極性、加極性のいずれかです。…」）。単語だけでなく書式も
    そろいます。製造番号は英字とハイフンを保ち、年も正しく出ます。
  - **単語リスト**：キーワード／別名、有効な値、音声コマンド、電気工学の用語集。
- **音（発音）によるあいまい照合のフォールバック**：完全一致のテキスト照合で
  キーワードが見つからない場合、アプリは文字起こし中の単語らしいまとまりの
  *発音*（ひらがな読み）をキーワードと比較します。Whisper が違う単語でも似た
  発音の語を書いた場合（例：「体重」を「対中」と間違える — どちらも「たい...」で
  漢字が違う）でも、認識されます。この場合、値がこの方法で復元されたことを知らせる
  メモがログに表示されるので、正しく取れているか一目で確認するとよいでしょう。
- **騒がしい現場向けのハムフィルター**：各クリップが Whisper に渡される前に、
  ハイパスフィルターが低周波のうなりや電源のハム音（変圧器・重機の近くでよく
  ある 50/60Hz とその高調波）を除去し、クリップを正規化して、大きな背景音に
  対して小さな声が埋もれないようにします。
- **スペクトルノイズ低減は使いません**（以前は実行していました）。騒音下の
  現場テスト録音で測定したところ、その処理による歪みのほうが、ノイズそのものより
  Whisper の認識を悪化させていました。再び有効にするには、`app_settings.json` に
  `"noise_reduction": true` を追加してください。

**測定結果**（48秒の現場テスト録音、GPU 上の `large-v3`、`tools/accuracy_test.py`
で読み上げ原稿と比較）：

| | 文字の誤り | 正しく入力された項目 |
|---|---|---|
| 以前の設定（ノイズ低減あり、単語リストのみ） | 7.1% | 6 / 8 |
| 現在の設定（ハムフィルターのみ、例文＋単語リスト） | 1.8% | 8 / 8 |

自分の録音で設定を確認するには、録音をアプリのフォルダーに置いて
`venv\Scripts\python tools\accuracy_test.py` を実行してください（現場テスト以外の
録音では `--reference 原稿.txt` を指定）。10通りの設定の組み合わせと、アプリの
現在の動作を比較します。

### 音声認識設定

**「音声認識設定...」** をクリックすると、コードを一切触らずに認識を調整できます —
変更は即座に反映されます（モデルがバックグラウンドで再読み込みされるため、保存後に
短い待ち時間があります）：

- **モデルサイズ**：`tiny` / `base` / `small` / `medium`（初期設定）/
  `large-v3-turbo` / `large-v3`。大きいモデルは — 特に騒がしい音声や専門用語で — 明確に精度が高く
  なりますが、1クリップあたりの処理は遅くなります。`medium` はバランスの良い
  初期設定です。精度がまだ十分でなく、発話ごとの待ち時間が長くなっても許容
  できる場合は `large-v3` を試してください。より速い応答が必要で、多少の精度を
  犠牲にしてもよい場合は `small` を試してください。
- **文字起こし前に低周波のハム音を除去する**：上で説明したハムフィルターと
  音量調整です。初期状態で有効です。現場テスト録音ではどちらでも結果は同じ
  だったので、オンのままで問題ありません。
- **音声区間検出（VAD）で無音を除去する**：Whisper 内蔵の VAD です。一般的には
  役立ちますが、プッシュ・トゥ・トークは各クリップをホットキーを押している間に
  すでに区切っているため、これは任意です — 発話の一番最初や最後の単語が
  切れてしまう場合は OFF を試してください。
- **NVIDIA グラフィックカード（GPU）を使用する**：次の節を参照してください。

### 認識を速くする

ログには、クリップごとの所要時間（「12.0秒の音声を9.4秒で認識しました」）と、
モデルの読み込み時に何で実行しているかが表示されます。以下の各項目が自分の PC と
録音でどれだけ効くかを確認できます。

- **CPU スレッド数 — 自動。** 音声認識エンジンは、PC のコア数にかかわらず、指定が
  なければ4スレッドしか使いません。アプリは物理コア1つにつきおよそ1スレッド
  （4〜8）を割り当てるようになりました。モデルも出力も同じで、設定の変更は
  不要です。自分で指定したい場合は、`app_settings.json` に `"cpu_threads": 6`
  のように追加してください。
- **NVIDIA GPU — `large-v3` のまま速くする方法。** 同じモデルが NVIDIA
  グラフィックカード上では何倍も速く動作します。音声認識設定で **「NVIDIA
  グラフィックカード（GPU）があれば使用する」** にチェックを入れてください。
  標準ではインストールされていない2つの NVIDIA ライブラリが必要です
  （ダウンロードは約 1.3 GB）。アプリを終了した状態で、アプリのフォルダーで
  次を1回実行してください。

  ```
  venv\Scripts\pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
  ```

  アプリは GPU を使う前に、カード、ドライバー、これらのライブラリを確認します。
  何かが不足している場合は CPU のまま動作し、不足しているものをログに表示します。
  PC に NVIDIA カードがあるのにこの設定がオフの場合も、ログで知らせます。万一
  GPU での起動中にアプリごと終了してしまった場合は、次回起動時にこの設定が
  自動的にオフになります。
- **`large-v3-turbo` — どの PC でも速く、精度はわずかに下がる。** `large-v3` の
  デコーダーを32層から4層に減らしたモデルです。`large-v3` より数倍速く、通常は
  `medium` より高精度ですが、`large-v3` と同一ではありません。頼る前に、実際の
  騒音下の録音で両者を比較してください。初めて選択したときにダウンロード
  されます（約 1.6 GB）。

### その他の試す価値があること

- キーワードは短く、互いに区別できるものにし、数値の語や他のキーワードの一部と
  して現れうるキーワードは避けてください。
- 一息で「キーワード → 数値 → 次のキーワード → 数値」と話せば、正しく分割
  されます（*次の* キーワードを探すことで、ある値がどこで終わり次が始まるかを
  判断します）。
- 大きな数値の場合、長い漢数字の連なりよりも、数字を読み上げるような発話
  （「ナナジュウニ」のような言い方）のほうが、Whisper は概して確実に文字起こし
  します — ただし、測定でよくある値（体重・温度・回数など）ではこれは通常問題に
  なりません。
- 音（発音）によるあいまい照合のフォールバックは、完全一致のキーワードが *まったく*
  見つからない場合にのみ働き、1回の発話につき1つのキーワードしか復元しません —
  これは失われかけた発話のための安全網であって、正確な発話の代わりではありません。
  これが常時発動しているようなら、それに頼るのではなくモデルサイズを上げるべき
  サインです。
- 本当に騒がしい現場では、どんなソフトウェア設定よりも、指向性マイクや
  口元／ヘッドセットマイクのほうが効果的なことが多いです — 除去パイプラインは
  定常的な背景ノイズを減らせますが、マイクの時点でひどく埋もれてしまった音声を
  完全に復元することはできません。

## 困ったときは

| 症状 | 対処 |
|---|---|
| `python` が「認識されません」と表示される | Python が PATH に追加されていません。`python` の代わりに `py -3.12` を使うか、「Add python.exe to PATH」にチェックを入れて Python を再インストールしてください。 |
| `pip install` で numpy や scipy のビルドに失敗する | Python が新しすぎます（3.13 以降）。Python 3.12 をインストールし、`venv` フォルダを削除して手順3をやり直してください。 |
| 「このシステムではスクリプトの実行が無効になっている」 | 環境を有効化しようとしています。その必要はありません：`venv\Scripts\python main.py`（または `start.bat`）で起動してください。 |
| `start.bat` が「not installed yet」と表示する | このフォルダで手順3が実行されていません（`main.py` の隣に `venv` フォルダがありません）。 |
| ホットキーが反応しない | アプリを管理者として起動してください（`start.bat` を右クリック）。または、ホットキー不要の「● セッション開始」を使ってください。 |
| 「The Hub could not be reached」/ モデルがダウンロードされない | そのモデルの初回使用時にインターネットにつながっていない（またはプロキシが huggingface.co を遮断している）状態です。接続してからもう一度モデルを選ぶか、モデルがある PC から `%USERPROFILE%\.cache\huggingface` をコピーしてください。アプリはそれまでのモデルで動き続けます。 |
| GPU にチェックを入れたのに、ログに CPU で実行と表示される | 足りないものがログに表示されています：手順4のコマンドを実行するか、NVIDIA のドライバーを更新してください。 |
| 認識がとても遅い | 「認識を速くする」を参照してください：GPU を使うか、GPU のない PC では `large-v3-turbo` / `medium` を使います。ログに各発話の処理時間が表示されます。 |
| セッションで文がまるごと抜ける | マイクの設定（手順7）：ノイズ抑制・オーディオの機能強化をオフにし、外付けマイクを使ってください。最後の手段として、`app_settings.json` に `"fill_silence": true`（試験的）を追加すると、言葉の間を毎回無音にしてしまうマイクで効果があります。 |
| すべての値が現在の行に入る、製造番号で行が見つからない、言葉が文字列の列に入らない | シートにキーワード設定がありません。「キーワード設定...」で、製造番号に **ID列**、言葉を入れる列に **文字列** のチェックを入れ、**想定される値** を入力してください（「数値だけでなく言葉も入力する」を参照）。 |
| 製造番号の英字が違う（TR ではなく DR） | 製造番号の列の **想定される値** に英字（`TR` または `TR-`）を入力してください。 |
| 「Ollama（ローカルのLLM）が起動していません」 | Windows 版の Ollama をインストールして起動してください（手順4b）。タスクトレイに表示されます。 |
| 「LLM … がまだダウンロードされていません」 | `ollama pull qwen3.5:9b` を1回実行してください（手順4b）。 |
| 「Word ファイルの作成には python-docx パッケージが必要です」 | アプリを閉じて `venv\Scripts\pip install -r requirements.txt` を実行してください。 |
| ウィンドウを動かすと重い | ウィンドウを小さくしてください（「既知の制限事項」を参照）。 |

ログ（ウィンドウ中央）には、何が聞き取られ、何が書き込まれ、何がなぜ書き込まれ
なかったかが表示されます — まずはここを確認してください。

## 既知の制限事項

- これは **デスクトップアプリ**（Tkinter）であり、Web アプリではありません —
  マイクが必要で、Windows 上でローカルに動作します。UI はモダンな Windows 11 の
  外観のために Sun Valley テーマ（`sv-ttk`）を使います。このパッケージが
  インストールされていなくてもアプリは動作しますが、その場合はクラシックな Tk の
  外観になります。
- **想定範囲と想定値は、これから入力する分にのみ適用されます** — 範囲や値の
  リストを設定しても、すでにシートにあるデータをさかのぼってチェックすることは
  ありません。設定より前のデータを確認したい場合は、古い行を手動で見直して
  ください。
- **セルを直接編集すると、ID列の行検索は行われません** — シリアル番号や日付の
  セルに新しい値を入力しても、そのセルが変わるだけで、そのIDをすでに使っている
  別の行を検索したり統合したりはしません。そうした統合が必要な場合は、直接編集
  ではなく音声／ID検索で行ってください。
- **録音の読み込みでは、確認なしに新しいID行が自動作成されます** — 毎回確認を
  出すリアルタイムのプッシュ・トゥ・トークとは異なります。これは意図的なもの
  （長い録音で項目ごとにポップアップに付き合わずに済むように）ですが、聞き間違えた
  IDが黙って不要な行を作ってしまう可能性があります。読み込み後は必ずログとシートを
  確認してください — ログには作成・一致したすべての行が記載され、「取り消し」は
  一番最後の値しか戻せないため、それより前を直すにはセルを直接編集することに
  なります。
- **読み込んだ録音の項目分割は、間（ポーズ）に基づきます** — 項目と項目の間に
  はっきりとした意図的な短い間を置いて話してください（ホットキーを離すのと
  同様に）。間を置かずに続けて言った項目は1つに結合されることがあり、項目の
  途中で長い間（文の途中で言いよどむ）を置くと、1つの項目が2つに分割される
  ことがあります。
- **ウィンドウが非常に大きいと、ドラッグが重くなります。** Tk（GUI ツールキット）は、
  ウィンドウが大きいほど移動が遅くなります（テーマや文字サイズはほとんど影響
  しません）。そのためアプリは、内容が収まるだけの大きさで開き、その後は閉じた
  ときの大きさを記憶します。大きく広げてドラッグが重くなった場合は、小さく
  戻してください（最大化すればドラッグ自体が不要になります）。
  `tools/window_drag_test.py` で、その PC での状況を測定できます。
- `keyboard` ライブラリのグローバルホットキーのフックは、Windows では管理者
  として実行したときに最もよく機能します。そうでない場合、ホットキーはアプリ
  ウィンドウがアクティブなときにしか効かないことがあります。
- Whisper の数値の文字起こしは非常に優秀ですが完璧ではありません — 「取り消し」
  の音声コマンドと、見える文字起こしボックスは、間違いを素早く見つけて直せる
  ように用意されています。
- 漢数字の解析は 万 の位までと、点 による単純な小数に対応しています — 変わった
  表現（半分 のような分数や、億 を超える数）には対応していません。
- キーワード照合は単純な部分文字列検索です（日本語にはスペースがないため、
  単語境界のチェックはありません） — 無関係な単語の中に現れにくいキーワードを
  選んでください。
- ID列の日付照合は、年を言わなかった場合は今年とみなします（「7月3日」→ 今年の
  7月3日）— 過去や未来の日付を記録する場合は、年を明示的に言ってください
  （2026年7月3日）。
- **シリアル番号の英字は、騒音下の録音で Whisper が最も聞き間違えやすい部分
  です。** アプリは認識したまま（「DR90524」）保持し、既存の行であれば数字から
  正しい行を見つけられますが、*新しい* 行を作成する場合は、聞き間違えた英字が
  そのままシートに入ります。録音から作成された行のIDは必ず確認してください。
  数字のみによる照合には、3桁以上の数字と、候補の行がちょうど1つであることが
  必要です。
- 先頭にゼロが付いた数字のみのシリアル番号（「00123」）は、数値の 123 として
  保存されます。
- **キーワード設定は、各 `.xlsx` の隣の `.voice_config.json` に保存されます。**
  コピーしたブック、名前を変えたブック、翌月の新しいシートにはこのファイルが
  ありませんが、以前に設定したブックと列が同じであれば、その列に対して最後に
  保存された設定（`main.py` の隣の `column_settings.json` に保存）が使われ、
  ログにその旨が表示されます。新しい列のブックで設定がない場合は、開いたときに
  設定するかどうかを尋ねます。設定するまでは、すべての列が数値列として扱われ、
  IDで行を探すこともできません。
- 語彙ヒントのプライミング（上記参照）は、Whisper の内部コンテキスト上限に
  安全に収まるよう、短いプロンプトに制限されています — 長いキーワードのリストが
  すべて毎回のプロンプトに入るわけではありませんが、直近に設定したキーワードが
  優先されます。

## 変更後の動作確認

解析処理のコードを変更したら、次を実行してください。

```
venv\Scripts\python tests\field_test.py
```

実際の現場テスト — 騒音のある現場で話した1件の検査記録を、6種類の Whisper
モデルで書き起こしたもの（聞き間違いもそのまま）— を、アプリの実際の解析処理と
行の処理に通し、一時的なワークブックの各セルに何が入るかを確認します。あわせて
各モジュールに組み込まれたチェックも実行します。マイク、音声認識モデル、
ウィンドウは不要で、数秒で終わります。すべて正常なら最後の行に
「111 of 111 checks passed」（チェックを追加すると数は増えます）と表示されます。`[FAIL]` の行には、期待した
値と実際に書き込まれた値が表示されます。

音声認識そのもの、ノイズ除去、録音の分割、GUI は対象外です。これらは実際の
録音で確認する必要があります。

## ファイル構成

- `start.bat` — ダブルクリックでアプリを起動（セットアップ後）
- `setup_ubuntu.sh` / `start.sh` — Ubuntu でのインストールと起動（「セットアップ（Ubuntu）」を参照）
- `platform_support.py` — Windows と Linux で処理が違う部分（フォント、拡大率、ファイルを開く、ビープ音、プッシュ・トゥ・トークの有無）
- `linux_audio.py` — Linux のマイク入力（PipeWire/PulseAudio の `pactl`/`parec` 経由、BTイヤホンを含む）
- `requirements.txt` — セットアップでインストールする Python パッケージ
- `samples/` — 設定済みの変圧器検査シートと、読み上げ用の台本・正解表：1人用（`practice_script`）、2人用の話者判定（`speaker_test_script`）、協議を含む立会試験の通し（`witness_test_script`。シート・話者・議事録をまとめて確認）
- `tests/field_test.py` — 実際の現場テストの書き起こしから作成した回帰チェック
  （「変更後の動作確認」を参照）
- `main.py` — GUIアプリ、エントリーポイント
- `recorder.py` — プッシュ・トゥ・トークによるマイク録音
- `audio_file_loader.py` —「録音を読み込み」機能のために、読み込んだ録音
  （wav/mp3/m4a）をデコードする
- `audio_segmenter.py` — 長い録音を、項目間の間（ポーズ）を検出して個々の項目に
  分割する
- `audio_preprocess.py` — 文字起こし前に適用するノイズ除去（ハムフィルター、
  スペクトルノイズ低減、正規化）
- `transcriber.py` — オフラインの音声認識（faster-whisper、日本語）
- `session_recorder.py` — ハンズフリーのセッション：連続した聞き取り、間での発話の区切り、バックアップ WAV
- `minutes/` — ローカルLLM（Ollama）による立会試験の議事録作成（LR-system から移植。プロンプト・話題の名寄せ・Word の書式はそのまま、処理を同期化）
- `speaker_detector.py` — 自社側（BTイヤホン装着者）と相手方の聞き分け（LR-system から移植）
- `session_review.py` — セッションの書き起こしファイルと確認ウィンドウ
- `tools/accuracy_test.py` — 自分の録音で、認識設定を読み上げ原稿と比べて評価するツール
- `tools/window_drag_test.py` — ウィンドウのドラッグが重くなる原因を切り分ける診断ツール
- `compute_device.py` — CPU スレッド数の決定、NVIDIA GPU を安全に使えるかの
  確認、新しいモデル名の対応付け
- `keyword_matcher.py` — 発話キーワードを Excel の列に照合する。加えて、聞き
  間違いに対する音（発音）ベースのあいまい照合のフォールバックも行う
- `phonetics.py` — キーワードのあいまい照合と想定値の照合の両方で使う、ひらがな
  読み／編集距離の共通ヘルパー
- `number_parser.py` — 話した／入力した数値（英語・日本語、漢数字を含む）を
  浮動小数点数に変換する
- `identifier_parser.py` — 行検索のために、ID列の値（シリアル番号、テキストID、
  日本語・西暦の日付）を解析する
- `text_parser.py` —「テキスト」列向けの一般的なフォールバッククリーンアップ
  （前後の日本語の助詞／断定の助動詞などのフィラーを取り除く）
- `expected_values.py` — 既知で限られた語彙を持つ列について、テキスト列の話した
  値を、設定された有効値のリストと照合する（完全一致または音による一致）
- `presets.py` — Whisper が専門用語を認識しやすくするための、組み込みの電気工学
  用語
- `excel_manager.py` — 対象の `.xlsx` ファイルの読み書き。ID列による行の検索／
  作成を含む
- `i18n.py` — 英語／日本語の GUI テキスト
