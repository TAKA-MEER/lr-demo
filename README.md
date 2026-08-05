# Voice → Excel Filler (offline, Windows, Japanese/English)

> **English** version first, **日本語** version below.
> 英語版が上、[**日本語版はこちら**](#日本語) が下にあります。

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

---

<a name="日本語"></a>

# 音声 → エクセル入力（オフライン、Windows、日本語／英語）

ホットキーを押しながら、列のキーワードと数値を話して、キーを離すだけ。その値が
Excelファイルの該当する列に入力されます。音声認識は
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) を使って
すべてお使いのパソコン上で動作します。クラウドとの通信は一切なく、モデルを
一度ダウンロードすれば、インターネットがなくても使えます。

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

**自由記述のテキスト**（メモ、名前など、有効な値の固定リストがないもの）の
場合は、「想定値」を空欄のままにします。するとアプリは一般的なクリーンアップに
フォールバックします。先頭の助詞（は/が/を など）と末尾の丁寧表現（です/でした/
だ など）があれば取り除くので、「は正常です」は「正常」になります。これは
以前と同じ動作ですが、今は主要な方法ではなく *フォールバック* です。列に想定値が
設定されていて、発話がそのいずれにも一致しなかった場合は、一般的なクリーンアップ
に切り替わったことを知らせるログが表示されるため、リストに不足している値を
追加すべきか、聞き間違いを直すべきかを判断できます。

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
3. 各項目は、リアルタイムのプッシュ・トゥ・トークと **まったく同じパイプライン**
   で文字起こしされ適用されます — 同じキーワード照合、同じ数値/テキスト/IDの
   解析、同じノイズ除去と語彙プライミングです。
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

1. Python がなければ **Python 3.10以上をインストール** します（python.org
   から。インストール時に「Add to PATH」にチェックを入れてください）。

2. **このフォルダで PowerShell を開き**、依存パッケージをインストールします：
   ```
   pip install -r requirements.txt
   ```
   `sounddevice` は Windows で追加のドライバーを必要としません（PortAudio が
   wheel に同梱されています）。`keyboard` はグローバルホットキーを確実に取得する
   ために **管理者として** 実行する必要があります — ホットキーが反応しない
   場合は、PowerShell を右クリック →「管理者として実行」して、そこからアプリを
   起動し直してください。

3. **初回起動時に音声モデルがダウンロードされます**（初期設定の `medium`
   多言語モデルで約1.5GB）。Hugging Face からダウンロードされ、
   `%USERPROFILE%\.cache\huggingface` にキャッシュされます。この初回
   ダウンロード後は、完全にオフラインで動作します。（注：このアプリは日本語を
   理解する必要があるため、`.en` 専用ではなく多言語モデルを使います。）後から
   「音声認識設定...」でモデルサイズを変更すると、そのサイズは初めて選んだときに
   ダウンロードされます。

4. **起動：**
   ```
   python main.py
   ```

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
   チェックを入れます。列が多い場合、リストはスクロールします — 「保存」ボタンは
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
キーワードの別名・ID列・ホットキーが保存されるため、次回同じファイルを開くときに
設定し直す必要はありません。別途 `app_settings.json`（`main.py` の隣）が、異なる
スプレッドシートをまたいで GUI の言語選択を記憶します。

## 精度の調整

聞き間違いを減らすために、いくつかの処理が自動的に行われます。

- **語彙プライミング**：話すたびに、設定したキーワード／別名と音声コマンド
  （「次の行へ」「取り消して」など）を列挙したヒントが Whisper に与えられます。
  これにより、本来なら想定されない専門用語について正しい単語を選びやすくなる
  効果が、はっきりと得られます。
- **音（発音）によるあいまい照合のフォールバック**：完全一致のテキスト照合で
  キーワードが見つからない場合、アプリは文字起こし中の単語らしいまとまりの
  *発音*（ひらがな読み）をキーワードと比較します。Whisper が違う単語でも似た
  発音の語を書いた場合（例：「体重」を「対中」と間違える — どちらも「たい...」で
  漢字が違う）でも、認識されます。この場合、値がこの方法で復元されたことを知らせる
  メモがログに表示されるので、正しく取れているか一目で確認するとよいでしょう。
- **騒がしい現場向けのノイズ除去**：各クリップが Whisper に渡される前に、
  ハイパスフィルターが低周波のうなりや電源のハム音（変圧器・重機の近くでよく
  ある 50/60Hz とその高調波）を除去し、スペクトルノイズ低減が定常的な背景
  ノイズを推定して差し引き、さらにクリップを正規化して、大きな背景音に対して
  小さな声が埋もれないようにします。これは初期状態で有効です。調整や一部を
  無効にする方法は下記を参照してください。

### 音声認識設定

**「音声認識設定...」** をクリックすると、コードを一切触らずに認識を調整できます —
変更は即座に反映されます（モデルがバックグラウンドで再読み込みされるため、保存後に
短い待ち時間があります）：

- **モデルサイズ**：`tiny` / `base` / `small` / `medium`（初期設定）/
  `large-v3`。大きいモデルは — 特に騒がしい音声や専門用語で — 明確に精度が高く
  なりますが、1クリップあたりの処理は遅くなります。`medium` はバランスの良い
  初期設定です。精度がまだ十分でなく、発話ごとの待ち時間が長くなっても許容
  できる場合は `large-v3` を試してください。より速い応答が必要で、多少の精度を
  犠牲にしてもよい場合は `small` を試してください。
- **文字起こし前に背景のハム音／ノイズをフィルターする**：上で説明したノイズ
  除去パイプラインです。初期状態で有効です — 静かな環境にいて、これが役立つ
  どころか悪影響を与えていると疑われる場合にのみ、OFF を試す価値があります
  （まれですが、一部のマイク／オーディオインターフェースの組み合わせで
  起こり得ます）。
- **音声区間検出（VAD）で無音を除去する**：Whisper 内蔵の VAD です。一般的には
  役立ちますが、プッシュ・トゥ・トークは各クリップをホットキーを押している間に
  すでに区切っているため、これは任意です — 発話の一番最初や最後の単語が
  切れてしまう場合は OFF を試してください。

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
- 文字を含む英数字のシリアル番号（例：「SN001」）は、数値として解析されるため、
  数字部分（001）のみが認識されます — 純粋に数値のIDにはよく機能しますが、
  文字と数字が混在したシリアル番号にはあまり向きません。
- **`.voice_config.json` ファイルは、対応する `.xlsx` ファイルの隣に、名前を
  一致させたまま置いておく必要があります。** 設定ファイルなしでスプレッドシートの
  名前を変えたり移動したりすると、アプリは初期設定のキーワード（列名そのもの。
  「（単位）」の接尾辞を除いたもの）にフォールバックします — 黙って失敗するのでは
  なくログでその旨を知らせます（「保存されたキーワード設定が見つかりません...」）
  が、対応する `.json` を元の場所に戻さない限り、「キーワード設定...」をやり直す
  必要があります。
- 語彙ヒントのプライミング（上記参照）は、Whisper の内部コンテキスト上限に
  安全に収まるよう、短いプロンプトに制限されています — 長いキーワードのリストが
  すべて毎回のプロンプトに入るわけではありませんが、直近に設定したキーワードが
  優先されます。

## ファイル構成

- `main.py` — GUIアプリ、エントリーポイント
- `recorder.py` — プッシュ・トゥ・トークによるマイク録音
- `audio_file_loader.py` —「録音を読み込み」機能のために、読み込んだ録音
  （wav/mp3/m4a）をデコードする
- `audio_segmenter.py` — 長い録音を、項目間の間（ポーズ）を検出して個々の項目に
  分割する
- `audio_preprocess.py` — 文字起こし前に適用するノイズ除去（ハムフィルター、
  スペクトルノイズ低減、正規化）
- `transcriber.py` — オフラインの音声認識（faster-whisper、日本語）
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
