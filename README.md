# Voice → Excel Filler (offline, Windows, Japanese/English)

Hold a hotkey, say a column keyword and a number, release. It lands in that
column in your Excel file. Speech recognition runs entirely on your machine
(via [faster-whisper](https://github.com/SYSTRAN/faster-whisper)) — no cloud
calls, works with no internet after the one-time model download.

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

**For free-form text** (notes, names — anything without a fixed set of
valid values), leave "Expected values" blank. The app falls back to
generic cleanup: it strips a leading particle (は/が/を etc.) and a
trailing polite ending (です/でした/だ etc.) if present, so "は正常です"
becomes "正常". This is the same behavior as before, but it's now a
*fallback*, not the primary strategy — if a column has expected values
configured and nothing in your speech matches any of them, you'll see a
log line telling you it fell back to generic cleanup, so you can tell
whether to add a missing value to the list or fix a mishearing.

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
   you'd release and re-press the hotkey).
3. Each entry is transcribed and applied through the **exact same
   pipeline** as a live push-to-talk press — same keyword matching, same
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

1. **Install Python 3.10+** from python.org if you don't have it (check
   "Add to PATH" during install).

2. **Open PowerShell in this folder** and install dependencies:
   ```
   pip install -r requirements.txt
   ```
   `sounddevice` needs no extra drivers on Windows (PortAudio ships with the
   wheel). `keyboard` needs to run **as Administrator** to catch global
   hotkeys reliably — if hotkeys don't register, right-click PowerShell →
   "Run as Administrator" and re-run the app from there.

3. **First run downloads the speech model** (~1.5GB for the default
   `medium` multilingual model) from Hugging Face and caches it under
   `%USERPROFILE%\.cache\huggingface`. After that first download, it's
   fully offline. (Note: this app uses a multilingual model, not the
   `.en`-only ones, since it needs to understand Japanese.) Switching
   model size later in "Speech Settings..." downloads that size the
   first time it's selected.

4. **Run it:**
   ```
   python main.py
   ```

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
   find/create a row rather than just filling in the current row. If you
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
spreadsheet, storing your keyword aliases, ID columns, and hotkey so you
don't have to redo it next time you open the same file. A separate
`app_settings.json` (next to `main.py`) remembers your GUI language choice
across different spreadsheets.

## Tuning accuracy

A few things now happen automatically to reduce mishearings:

- **Vocabulary priming**: every time you speak, Whisper is given a hint
  listing your configured keywords/aliases and the voice commands
  ("次の行へ", "取り消して", etc.). This measurably helps it pick the
  right word for domain-specific vocabulary it wouldn't otherwise expect.
- **Phonetic fuzzy fallback**: if no keyword is found by exact text match,
  the app compares the *pronunciation* (via hiragana readings) of
  word-like chunks in the transcript against your keywords. If Whisper
  wrote a different but similar-sounding word (e.g. mistaking "体重" for
  "対中" — both "tai...", different kanji), it's still recognized. When
  this happens you'll see a note in the log flagging that a value was
  recovered this way — worth a quick glance to confirm it got it right.
- **Noise cleanup for noisy sites**: before each clip goes to Whisper, a
  high-pass filter removes low-frequency rumble and electrical mains hum
  (common near transformers/heavy machinery — 50/60Hz and its harmonics),
  spectral noise reduction estimates and subtracts steady background
  noise, and the clip is normalized so quiet speech over a loud
  background isn't lost. This runs by default; see below to tune or turn
  parts of it off.

### Speech Settings

Click **"Speech Settings..."** to tune recognition without touching any
code — changes take effect immediately (the model reloads in the
background, so there's a short pause after saving):

- **Model size**: `tiny` / `base` / `small` / `medium` (default) /
  `large-v3`. Bigger models are meaningfully more accurate — especially
  on noisy audio and technical vocabulary — but slower per clip.
  `medium` is a good default balance; if accuracy is still not good
  enough and you can tolerate a longer pause after each utterance, try
  `large-v3`. If you need faster responses and are willing to trade some
  accuracy, try `small`.
- **Filter background hum/noise before transcribing**: the noise-cleanup
  pipeline described above. On by default — worth trying OFF only if
  you're in a quiet environment and suspect it's doing more harm than
  good (rare, but possible on some mic/audio-interface combinations).
- **Trim silence with voice-activity detection**: Whisper's built-in VAD.
  Generally helpful, but since push-to-talk already bounds each clip to
  when you're holding the hotkey, it's optional — try turning it OFF if
  words at the very start or end of what you say keep getting cut off.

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
- Alphanumeric serial numbers with letters (e.g. "SN001") will have only
  the numeric part (001) recognized, since it's parsed as a number —
  works well for purely numeric IDs, less well for mixed letter/number
  serials.
- **The `.voice_config.json` file must stay next to its matching `.xlsx`
  file, with matching names.** If you rename or move the spreadsheet
  without its config file, the app falls back to default keywords (the
  column name itself, minus any "(unit)" suffix) — it'll tell you this in
  the log ("No saved keyword config found...") rather than fail silently,
  but you'll need to redo "Configure Keywords..." unless you put the
  matching `.json` back in place.
- Vocabulary-hint priming (see above) is capped to a short prompt to stay
  safely within Whisper's internal context limit — a long list of
  keywords won't all make it into every single prompt, but your most
  recently configured keywords are prioritized first.

## Files

- `main.py` — GUI app, entry point
- `recorder.py` — push-to-talk microphone capture
- `audio_file_loader.py` — decodes an imported recording (wav/mp3/m4a)
  for the "Import Recording" feature
- `audio_segmenter.py` — splits a long recording into individual entries
  by detecting pauses between them
- `audio_preprocess.py` — noise cleanup (hum filter, spectral noise
  reduction, normalization) applied before transcription
- `transcriber.py` — offline speech-to-text (faster-whisper, Japanese)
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
