# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Windows desktop tool that converts Rockwell Studio 5000 / Logix Designer ladder rungs between
**Neutral text** (`XIC(a)OTE(b);`) and **ASCII** (`SOR XIC a OTE b EOR`), both directions, with
live auto-detection. Python 3.12 + Tkinter, standard library only at runtime, shipped as a
PyInstaller `--onefile --windowed` exe. No network access and no telemetry — keep it that way.
Git repository, published on GitHub as `eholmes96/studio5000-rung-converter`.

`README.md` is the user-facing manual and the place to look for detail on any feature. This file
covers what you need to work on the code and what the README doesn't say.

This project was handed over from another Claude account; treat this file as the source of
truth. Machine-specific details (folder paths, shortcut locations) are deliberately kept out of
the repo and live in Claude Code's local memory instead.

## Commands

```bash
python converter.py                  # launch the GUI
python converter.py --selftest       # parser/emitter suite, exit 0 = pass
python test_gui.py                   # GUI suite, exit 0 = pass
python converter.py --crash-test     # crash on purpose; the next start shows the report
python converter.py --version        # print the version number
```

- `test_gui.py` builds the real app and drives it — a window flashes for a few seconds. It needs
  an interactive desktop session. It backs up and restores the user's colour settings file.
- Neither suite can run a single test; each runs everything in one pass. For a quick check, call
  the functions directly:
  `python -c "import converter as c; r = c.convert('XIC(a)OTE(b);'); print(r.kind, r.output, r.warnings)"`
- The self-test is also in the GUI: Help → Run self-test (dev), or Ctrl+Alt+T.
- There is no linter or formatter configured.

Build, from the project folder:

```bash
python -m PyInstaller --noconfirm --noupx --onefile --windowed --name Studio5000RungConverter --version-file version_info.txt converter.py
dist/Studio5000RungConverter.exe --selftest
```

`--noupx` keeps the exe unpacked even on a machine that has UPX, because UPX-packed
PyInstaller exes trigger more antivirus false positives. The command regenerates
`Studio5000RungConverter.spec` on every build, so change build options in the command (here
and in README), never by editing the spec. Then delete `build/` and `__pycache__/`. Toolchain
at handover: Python 3.12.10, PyInstaller 6.21.0.

**A change is done when** both suites pass, the exe has been rebuilt, and the rebuilt exe passes
`--selftest`. The user runs the exe through shortcuts, not the source — an earlier session skipped
the rebuild and the user ran a stale exe for weeks without a finished feature.

## Architecture

Everything is in `converter.py`, layered top to bottom:

1. **Config tables** (top of file, meant to be edited): `KNOWN_INSTRUCTIONS` (199 mnemonics
   extracted from the 1756-RM014D-EN-P neutral-text table, pp. 210–221; RM014E pp. 211–222 has the
   same 199), `V36_MNEMONIC_UPDATES`
   (16 renames), `AOI_INSTRUCTIONS` (ships empty — see below), `EXPRESSION_OPERAND_INDEX`,
   `DEFAULT_SYNTAX_COLORS`, `WORD_DELIMITERS`, `MAX_BRANCH_DEPTH`. `INSTRUCTION_SET` is the union.
2. **Rung model**: a rung is a list of `Instruction(mnemonic, operands)`, `Branch(legs)` or `Raw`.
3. **Parsers**: `_parse_neutral` is a character scanner tracking paren depth, bracket depth and
   `$`-escaped `'string'` literals, so `Tag[1,2]` and `CPT(d,(a+b)*c)` survive. `_parse_ascii`
   tokenizes (a `"quoted run"` is one operand), then each mnemonic greedily consumes operand
   tokens until the next mnemonic or keyword. Both return `(rungs, warnings, spans, comments)`;
   the public `parse_neutral`/`parse_ascii` return only `(rungs, warnings)`.
4. **Emitters**: `emit_neutral_lines` / `emit_ascii_lines` return one string per rung. The panes
   show them one per line; the clipboard gets them joined into one line.
5. **Pipeline**: `detect()` → `convert()` → a `Conversion` holding the single-line output, the
   display lines for both panes (comment lines included), `input_single`, `neutral_lines` and
   `comments` (one per rung, `None` when absent), and warnings.
6. **Rung comments**: in the panes a comment is whole lines starting with `//`, above its rung.
   Both parsers recognise them (`_comment_starts_here`) and give each to the rung that the next
   logic after it belongs to (`attach_comment`). `detect()` strips them first. `read_shs`,
   `build_shs` and `shs_pane_text` handle Studio's rung scrap files; see the Studio facts below.
7. **Syntax highlighting reuses the parsers**: `highlight_spans()` calls the same `_parse_*`
   functions and maps their spans to Tk line/column positions. Colouring always matches how the
   text will actually be converted — that is how an unregistered AOI can be shown in red.
8. **Batch Replace engine** (module level, no Tk, just above the `.shs` code):
   `needle_pattern` (also used by `App._pattern`, so Find & Replace and the table match alike),
   `batch_replace` (one alternation regex, longest find first, so a value is never replaced
   again) and `batch_status` (the `BATCH_*` value behind each row 0 colour).
9. **GUI**: `launch_gui()` defines `ProxyText`, `RungPane`, `HoverHint`, `TextCell`,
   `BatchTable` and `App` *inside* the function.
   `test_gui.py` depends on that: it patches `tk.Tk.mainloop`, finds the `App` among the root
   window's children, and calls its methods directly.

Flows in `App` that are easy to break:

- Typing triggers `on_input_change` → 250 ms debounce (0 on paste) → `do_convert`. `do_convert`
  wraps `_convert_now` in try/except because Tk silently swallows exceptions in `after()`
  callbacks. On failure `_conversion_failed` clears the output *and* `current_output`, so Copy can
  never hand over the previous input's rungs. Keep that guard.
- `reformat=True` rewrites the input pane as one rung per line. It runs only on paste, load, Swap
  and Format rungs — never while typing, because the caret would jump. The user approved this.
- The rung gutter is a Canvas numbered from 0 using `dlineinfo` per logical line, so it stays
  aligned with word wrap on. It skips comment lines (`RungPane.rung_numbers`, cached on
  `ProxyText.edit_serial`) and steps to each line's start, never `+1line`, which keeps the column
  and lands on a wrapped continuation row. `ProxyText` renames the Tk widget command to raise
  `<<Changed>>` on every insert, delete and scroll.
- Find & Replace edits the input pane only. Highlight all greys every match in *both* panes; the
  blue `sel` marks the active match in the input pane, and Replace acts only on that one. With
  Include comments off, `_matches` and `_skip_ranges` keep counting, highlighting, Find next,
  Replace and Replace all out of comment lines.
- Swap moves the output's *display* lines, not `current_output`, so the comments come along.
- Batch Replace: `App.vpanes` (vertical) holds `App.panes` and, while `batch_var` is on,
  `batch_table`; `toggle_batch` adds and forgets it, so its cells survive hiding. `vpanes` has a
  fixed requested height so its children can't squeeze the status bar. `find_options` shows
  while the find bar *or* the table is open (`_show_find_options`).
- `BatchTable` never stores results. `compute_rows` converts from the live input and cells on
  each copy or preview; keep it that way, so a stale routine can't be copied. A row is refused
  if it fails to convert or changes format or rung count. `copy_all` is all or nothing, adds
  `SOR ` to each later routine in ASCII, and re-converts the joined line before copying, with
  a spare empty rung for `convert()` to drop so a routine ending in one isn't miscounted.
- Rows and columns are added only by `ensure_blank`, when a cell is *left* (focus out, the
  movement keys, or a click anywhere via `bind_all`), never while typing. `_popup` calls
  `on_click` itself because it returns `"break"`. Deleting goes through `_load`, which rewrites
  the values and trims widgets from the end; `_loading` stops focus-out committing mid-way.
- The table is four canvases (corner, headings, fixed columns, cells) with fixed row heights
  and column widths, scrolled together by `_yview`/`_xview`. `refresh` (debounced 200 ms)
  does nothing while the table is hidden.
- The preview popup reuses `RungPane` and `highlight_spans`, is placed within `work_area`, and
  must not take focus. It is closed on hide, row delete, minimise and when its content changes.
  Its height is computed from the line widths (`wrapped_rows`), not read from the widget,
  which has no width until shown and takes seconds to count pixels on a long routine.
- `batch_tests` in `test_gui.py` drives the table with synthetic Tk events. When driving it,
  `cell_menu`/`row_menu` return the menu without posting it; don't call `_popup`, which blocks.
- `load_path` and `save_shs_to` are the dialog-free halves of Load and Save .shs; the GUI tests
  call them directly. `load_path` reads the file and hands the bytes to `load_data`, which
  drops share.
- Drag and drop: `DropTarget` (module level, ctypes OLE `IDropTarget`, no packages) registers
  Tk's outer frame window, `GetParent(winfo_id())`. That window exists only once the toplevel
  is mapped, so `App` registers on its first `<Map>`; on the first idle pass,
  `RegisterDragDrop` fails with `DRAGDROP_E_INVALIDHWND`. Only `DROPEFFECT_COPY` is ever
  returned, so a move-only drag is refused and the source never deletes rungs. On drop, a
  `CF_HDROP` file wins over `CF_UNICODETEXT` and is read *during* `Drop`, because Studio's scrap
  is a temp file.
- **The OLE methods must never call Tk**, not even `after()`. OLE calls them from inside Tk's
  event loop, and a Tk call there makes the next Python callback abort the process ("Fatal
  Python error: PyEval_RestoreThread ... GIL is released", exit `0xC0000409`). That was the
  first version's crash on a real Studio drag on 2026-10-30. `Drop` only appends to
  `DropTarget.pending`, and `App._poll_drops` (every `DROP_POLL_MS`) calls `handle_drop` from
  Tk's own loop. The GUI tests call the vtable directly with a shell-made data object, and
  once more from a native `SetTimer` callback under `root.tk.mainloop()`, which reproduces
  the real path. Direct calls alone did not catch the crash.
- Problem reports: `root.report_callback_exception` is `App.report_callback_error`. It opens a
  non-modal `show_problem` window, appends to `errors.log`, and shows each error (type, file,
  line) once per session. `start_crash_log` arms `faulthandler` to `crash-<pid>.log`, and
  `stop_crash_log` deletes it on a clean exit. In a no-console process it also reopens the
  UCRT's stderr onto that file, so Python's own "Fatal Python error: ..." line is kept (3.12's
  `Py_FatalError` disables faulthandler before aborting, so without this the log is empty).
  The UCRT must be loaded as `api-ms-win-crt-stdio-l1-1-0`. The exe loads two ucrtbase.dll
  copies, and a bare `"ucrtbase"` gets PyInstaller's bundled one, which Python doesn't write
  through. `pythonw` loads only one copy, so the GUI tests can't catch that. **After every
  build**, run the exe with `--crash-test` under a temp `APPDATA` with null std handles. The
  log must start with "Fatal Python error: --crash-test", and the next start must show the
  Crash report window. At start,
  `collect_crash_reports` turns leftover non-empty logs into `Crash report <time>.txt`, which
  `show_crash_reports` displays. Everything lives in `crash_dir()` (next to settings). The GUI
  tests patch `crash_dir` to a temp folder; never let them touch the user's real one.

## Rules the output must follow

- **Copy and Save always produce one line with no newline characters**, and saved files have no
  trailing newline. They never carry comments; only Save .shs does. Studio treats every newline in pasted ASCII as a rung break and inserts empty
  rungs. This is the reason the tool exists.
- ASCII: rung 0 has no leading `SOR`; every later rung starts with `SOR`; every rung ends with
  `EOR`. When reading, a rung ends at `EOR` *or* at the next `SOR`, so a missing `EOR` is tolerated.
- Drop at most one trailing empty rung (the END rung Studio adds when copying a whole routine).
  Never drop an empty rung in the middle.
- Neutral → ASCII needs no instruction table. ASCII → Neutral has to guess which tokens are
  instructions: the known set wins, then the shape `^[A-Z]{2,4}[0-9]?$`. `LIMIT`, `TRUNC`,
  `TO_BCD` and `BCD_TO` fail that shape, so they must stay in the known set or they get folded
  into the previous instruction's operands.
- `FIXED_OPERAND_COUNT` (192 entries, each with its page) stops those instructions at their
  count. A surplus name-shaped token becomes an unknown instruction and a surplus of any
  other shape stays an operand, and both warn with the rung number. Counts are the operand
  counts in the neutral-text table of 1756-RM014E-EN-P (Nov 2026, supersedes RM014D; same
  199 mnemonics), pp. 211–222. Extracted 2026-12-01 with `pdftotext` in three modes, which
  agreed. Left out on purpose: `JSR`/`SBR`/`RET` (variable lists) and `CMP`/`CPT`/`FAL`/`FSC`
  (unquoted-expression recovery needs the surplus tokens). A count that is too low splits
  valid rungs. The self-test pins the table with spot formats and a SHA-256 fingerprint,
  because the per-entry checks read their counts from the table and can't catch a wrong
  one. Change an entry only from the manual, then update the fingerprint.
- Rockwell's literature server returns 403 to scripts, so the user downloads the PDF by hand.
  `pypdf` fails on the table pages; `pdftotext -layout` reads them.
- In ASCII, an operand containing whitespace is wrapped in double quotes, and only then.
- Never convert between v35 and v36 mnemonic spellings; reproduce whatever spelling came in.
- Nesting deeper than `MAX_BRANCH_DEPTH` (100) raises `ConversionError`; the emitters are
  recursive and would otherwise exhaust the stack around 994 levels.
- A `.shs` that comes in unchanged must go out byte for byte. Keep Studio's quirks, such as a
  comment's trailing line break (shown as an empty `//` line).

## Facts about Studio that aren't in Rockwell's manuals, or where they conflict

- **Expression quoting** — Studio's ASCII copy wraps a `CPT`/`CMP`/`FAL`/`FSC` expression in
  double quotes. The user confirmed this from real Studio output; no manual documents it.
- **v36 renamed 16 mnemonics** (`MOV`→`MOVE`, `GRT`→`GT`, `EQU`→`EQ`, …). The authority is the
  Studio 5000 online help, *Instruction Set → Updated instruction mnemonics*. The import/export
  manual still lists only the legacy names, in both 1756-RM014D (Sept 2025) and RM014E (Nov 2026). Greater-than is `GT`, not `GR`.
- RM014's branch examples use `[,A B]` — that leading comma is an empty first leg, not required
  syntax. Real Studio output writes `[leg,leg]`. Both parse.
- **Studio's Ctrl+C carries no rung comments.** Checked 2026-10-29: the clipboard held only
  plain text and a bitmap. Dragging rungs out of a routine makes a rung scrap file
  (`RSLogix 5000 RLL Scrap '...'.shs`) that does carry them, and dragging a `.shs` into a
  routine inserts its rungs and comments.
- **Rung scrap layout**: a header (`CScrapFileHeader` class record plus a UTF-16 CString
  label: `rung` for a one-rung file, `rungs` for three; seen 2026-10-30), then UTF-16LE text. Entries end in LF: `RG: <neutral>;`, then
  `RC: <comment>` for the rung *before* it, with CR LF inside comments. There are no counts or
  checksums. The whole file is written in C text mode, so every `0x0A` byte is stored as
  `0x0D 0x0A`. The tool undoes and redoes that at byte level.
- Verified in Studio 2026-10-29: script-built files (unchanged, one comment edited, one tag
  renamed) dragged back in correctly. So did two files written by the app's own Save .shs
  button: one saved unchanged, one after Replace all renamed a tag in one rung.
- Verified by the user after the crash fix: commented rungs dragged from Studio onto the
  converter load with their comments. Pasting them back with Ctrl+V still loses the comments,
  because Copy output is plain text; use Save .shs and drag the file in.
- **Dragging rungs out of Studio onto another program** (checked 2026-10-30 with a probe
  window) offers `CF_UNICODETEXT`, `Neutral Text Rung` (operands in `{}`), three binary
  `... Ladder Element Ver ...` formats, two pictures, and `CF_HDROP` (ANSI, not wide) naming a
  scrap Studio has just written to `%TEMP%`. Allowed effects were copy|move. Windows blocks
  drops from an elevated (Run as administrator) program onto an unelevated one.

## Working with this user

- A controls engineer who checks results by pasting into a live Studio session. Say clearly when
  something hasn't been checked that way.
- **Custom AOI names are the user's intellectual property.** Never write them into code, README,
  tests, this file or memory — even names you notice in a screenshot or a pasted routine.
  `AOI_INSTRUCTIONS` ships empty on purpose. Renaming is not enough: never put a custom AOI's
  operands, parameters, purpose or behaviour into the repo either. The only non-Rockwell
  instruction names allowed are meaningless placeholders (`Example_Aoi_1`, `Example_Aoi_2`,
  `EXAMPLE_AOI`, `XYZQ`) with meaningless operands (`Tag_A`, `Tag_B`, `A`, `B`).
- **The repo is public, so no plant tag names either.** The canonical fixtures are real Studio
  output with every tag renamed. Rungs the user pastes in carry real tag and AOI names; rename
  them before they go into a fixture, the README, a commit message or an issue.
- Prefers answers researched from Rockwell's own documentation. When a source and real behaviour
  disagree, document it in README's Sources section.
- Layout they chose (2026-12-23): three rows above the panes. Row 1 `self.toolbar` (buttons
  only), row 2 `self.findbar` (fields, the ↔ swap-fields button right after Replace, Find
  next/Replace/Replace all, counter), row 3 `self.optionsbar` (every checkbox: Batch Replace,
  Word wrap, Sync scroll, then `self.find_options` holding the four find checkboxes, which hide
  with the find bar unless the Batch Replace table is open). ↔ rather than ⇄ because Segoe UI draws ⇄ like `=` at button
  size. Its hover text comes from `HoverHint`.
- UI defaults they chose: Find & Replace open; Highlight all, Word wrap and Sync scroll on;
  Include comments off (to the right of Whole word); comments dark green above their rung. Alt
  shortcuts have an underlined letter: **C**opy output, Copy inpu**t**, **S**wap, **F**ormat
  rungs, **W**ord wrap, Fin**d** next, **R**eplace, Replace **a**ll. The menu bar deliberately has
  no Alt mnemonics so Alt+F reaches Format rungs. Double-click and Ctrl+Left/Right (±Shift)
  share `WORD_DELIMITERS`: `space ( ) [ ] , ; " ' .`. `.` became a delimiter at their request
  on 2026-12-08 (it used to be excluded); `:` is still deliberately not one. Ctrl+Right stops
  at word ends, Ctrl+Left at word starts. Ctrl+Up/Down (±Shift) jump between rungs (numbered
  lines; comment lines skipped). Ctrl+Shift+F is Ctrl+F plus the focused pane's one-line
  selection in the Find field.
- Batch Replace choices they made: that name; off by default; table below the panes at half
  height; button labels `Copy Input All` / `Copy Output All`; a blank cell keeps the original
  and is marked yellow; matching follows the checkboxes; a new row or column appears when a
  filled last one is left.
- Update README whenever behaviour changes.

## Windows pitfalls

- The GUI suite's Alt-key checks send key events and need the test window to have focus. If
  the user is typing elsewhere during a run they can fail. Re-run before suspecting a change.
- A process started from a shell inherits its std handles, so it is not a true no-console run.
  To test exe-like behaviour, start `pythonw` with `STARTF_USESTDHANDLES` and null handles
  (as `test_gui.py` does), or use `Start-Process`.
- A mutant that opens a message box blocks a GUI run forever. Give mutation harnesses a
  subprocess timeout.
- Python edit scripts fed through a Bash heredoc have repeatedly turned `"\n"` in the code into
  real line breaks. Use the Edit tool, or `chr(10)`, for any text containing `\n`.

- The working folder is cloud-synced. `rm -rf dist` can delete the exe and then fail on the
  directory, leaving no binary. Let PyInstaller overwrite in place instead.
- If the user has the app open, Windows locks the exe. Don't kill their session: build with a
  temporary `--distpath`, verify there, then rename the running exe and copy the new one in.
- The exe is `--windowed`; `_ensure_console()` re-attaches to the parent console so `--selftest`
  can print.
- The user launches `dist\Studio5000RungConverter.exe` through shortcuts named
  `PLC Text Changer.lnk` (locations in local memory, not here). They store absolute paths, so
  recreate them if the folder or machine changes. `*.lnk` is git-ignored.
- Put permanent tests in this folder. Scripts left in temporary directories are wiped between
  sessions (an 80-check suite was lost that way before `test_gui.py` existed).
- With Git Bash, `sed` replacements containing backslashes can silently drop them. Use an editor
  tool or Python for text with Windows paths in it.

## Git and publishing

- Tracked: the code, both test files, `version_info.txt`, `README.md`, this file and `.gitignore`. Ignored: `dist/`,
  `build/`, `__pycache__/`, the generated `.spec` and `*.lnk`.
- Commits use the repo-local identity `eholmes96` with the GitHub noreply address, never a
  personal email. Check with `git config --local user.email` before committing.
- The exe is never committed. Ship it as a GitHub Release asset.
- Before every commit, grep the diff for plant tag names, AOI names, and anything naming the
  user's employer or a local folder path.
- `version_info.txt` holds the exe's Windows file properties. It has no CompanyName or
  copyright on purpose (no employer name in the repo).

## Versions

- Current version: **1.1.0** (2026-12-23). 1.0.0 was the first numbered one, the same day.
  Semantic versioning: PATCH for fixes, MINOR for features, MAJOR when existing input would convert differently.
- The number lives in `__version__` (top of `converter.py`) and twice in `version_info.txt`
  (`filevers`/`prodvers` tuples and the `FileVersion`/`ProductVersion` strings). `test_gui.py`
  fails if they disagree. It shows in the window title, Help → About, `--version`, the
  self-test header, each `errors.log` entry and the exe's Properties → Details.
- To release: bump all three places, add an entry under README's *Version history*, run both
  suites, rebuild the exe and run its `--selftest`, commit, then tag `v<version>` and push the
  commit and the tag. Bump only when the user asks for a new version.
- Crash logs carry no version line on purpose: `collect_crash_reports` treats an empty log as
  "no crash", so a header would turn every killed run into a false crash report.

## Open backlog

From a code review in August 2026. All still open at handover.

Worth doing:
- `load_file` has no size limit, and the dialog offers All files. A 25 MB binary freezes the
  window for about 5 s.
- `_convert_now` parses three times per keystroke: `convert()` plus a `highlight_spans()` for
  each pane. About 5 MB of rungs costs roughly 5 s per debounce. Reuse the spans from the first
  parse.

Minor:
- `detect()` strips parenthesised operands at most 4 times, so deeper nesting could leave a
  keyword visible and misdetect the format.
- `_ascii_tokens` splits `Raw` pass-through text on whitespace, though README says it passes
  through untouched.
- The self-test computes `total = len(checks) + 3`, which under-reports how many checks ran.
- `ProxyText._proxy` swallows every `TclError`.
- An unterminated `'string` literal swallows the rung's terminating `;`.
- The exe is unsigned, so other machines show a SmartScreen warning on first run.

Ideas, not started:
- Paste a `.shs` after Ctrl+C on the file in Explorer.
- Drag rungs out of the converter straight into Studio (an OLE drop *source*), so Save .shs
  isn't needed.
- Have Copy also put a `.shs` on the clipboard as a file (`CF_HDROP`), so Ctrl+V in Studio
  brings the comments. This depends on whether Studio's paste accepts a copied `.shs` file
  (Ctrl+C on it in Explorer). The user hasn't tried that yet.

Not yet checked against a live Studio session:
- Batch Replace, in detail: the user tried it on 2026-12-23 and said it works, but not which
  copies they pasted into Studio. Ask before relying on the joined `Copy Input All` /
  `Copy Output All` lines being confirmed there.
- Comments with non-ASCII characters, whose bytes can contain `0x0A`, through a `.shs`.
- Omitting `SOR` on rung 0.
- Leaving space-free expressions unquoted.
- `LIMIT`, `TRUNC`, `TO_BCD` and `BCD_TO` on real v36 routines (the test fixtures are synthetic).
- The `FIXED_OPERAND_COUNT` split (an unregistered AOI after `XIC` etc.) on a real routine.

## After a transfer to a new account or machine

- Colour choices are saved per user in `%APPDATA%\Studio5000RungConverter\settings.json`, so a
  new account starts with the default colours.
- On a new machine: `pip install pyinstaller`, then recreate the shortcuts. A new Claude
  account on the same machine needs neither.
- `pypdf` was used once to extract the instruction list from the RM014 PDF. The app doesn't need it.
