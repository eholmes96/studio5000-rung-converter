#!/usr/bin/env python3
"""
GUI regression tests for the Studio 5000 rung converter.

    python test_gui.py            # run them all, exit 0 on success

Complements `python converter.py --selftest`, which covers the parser and
emitters. This file covers the Tkinter layer: the panes, gutter, find & replace,
accelerators, syntax colouring, and the failure paths.

It builds the real application, drives it through its own methods and synthetic
events, then closes it -- there is no mocking of the widget layer. A window will
flash on screen for a second or two; that is expected.

Requires no test framework and no network access.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import traceback
import tkinter as tk
from tkinter import font as tkfont

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import converter                                            # noqa: E402

FAILURES: list[str] = []
PASSED = 0
_section = ""


def section(title: str) -> None:
    global _section
    _section = title
    print(f"\n{title}")


def check(label: str, condition, detail="") -> None:
    global PASSED
    ok = bool(condition)
    if ok:
        PASSED += 1
    else:
        FAILURES.append(f"{_section} :: {label}" + (f"  ({detail})" if detail else ""))
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" -> {detail}" if detail else ""))


def find_app(root):
    return [w for w in root.winfo_children()
            if w.winfo_class() in ("TFrame", "Frame")][0]


def tags_at(pane, word):
    """Syntax tags covering the first occurrence of `word` in a pane."""
    idx = pane.text.search(word, "1.0", "end")
    if not idx:
        return None
    return sorted(t for t in pane.text.tag_names(idx)
                  if t in converter.SYNTAX_CATEGORIES)


def run_tests(root):
    app = find_app(root)
    root.deiconify()
    root.update()

    # ---------------------------------------------------------------- defaults
    section("Startup defaults")
    check("find bar open by default", app.findbar.winfo_ismapped() == 1)
    check("word wrap on by default", app.wrap_var.get() is True)
    check("panes actually wrapping",
          str(app.input_pane.text.cget("wrap")) == "word"
          and str(app.output_pane.text.cget("wrap")) == "word",
          app.input_pane.text.cget("wrap"))
    check("highlight all on by default", app.hilite_var.get() is True)
    check("sync scroll on by default", app.sync_var.get() is True)
    check("find history starts empty", app.find_combo.cget("values") in ("", ()))
    check("detection label starts blank", app.detect_label.cget("text") == "—",
          app.detect_label.cget("text"))

    # ------------------------------------------------------------- conversion
    section("Conversion and display")
    app.set_input_text(converter.CANON_NEUTRAL)
    app.do_convert(reformat=True)
    root.update()
    nrungs = converter.CANON_ASCII.count("EOR")
    check("detects Neutral", app.detect_label.cget("text") == "Neutral detected",
          app.detect_label.cget("text"))
    check("output label reads ASCII", app.output_label.cget("text") == "ASCII")
    check("output is canonical ASCII", app.current_output == converter.CANON_ASCII)
    check("output has no newline", "\n" not in app.current_output)
    check("output pane shows one rung per line",
          int(app.output_pane.text.index("end-1c").split(".")[0]) == nrungs)
    check("input pane reformatted to one rung per line",
          int(app.input_pane.text.index("end-1c").split(".")[0]) == nrungs)
    check("no warning banner for clean input", app.warn_label.winfo_ismapped() == 0)

    section("Rung gutter")
    app.output_pane._redraw_gutter()
    root.update()
    nums = [app.output_pane.gutter.itemcget(i, "text")
            for i in app.output_pane.gutter.find_all()]
    check("numbers rungs from 0", nums[:3] == ["0", "1", "2"], nums[:4])
    check("one number per rung", len(nums) == nrungs, len(nums))

    section("Clipboard is always the single-line form")
    app.copy_output()
    root.update()
    check("copies canonical ASCII", root.clipboard_get() == converter.CANON_ASCII)
    check("clipboard has no newline", "\n" not in root.clipboard_get())
    app.copy_input()
    root.update()
    check("copy input gives single-line neutral",
          root.clipboard_get() == converter.CANON_NEUTRAL)

    section("Swap")
    app.set_input_text(converter.CANON_NEUTRAL)
    app.do_convert(reformat=True)
    app.swap()
    root.update()
    check("swap flips to ASCII", app.detect_label.cget("text") == "ASCII detected",
          app.detect_label.cget("text"))
    check("swap output is canonical Neutral",
          app.current_output == converter.CANON_NEUTRAL)

    # -------------------------------------------------------- find & replace
    section("Find and replace (input pane only)")
    app.set_input_text(converter.CANON_NEUTRAL)
    app.do_convert(reformat=True)
    app.find_var.set("QuickStopOK")
    app.update_match_count()
    root.update()
    check("match counter", app.match_label.cget("text") == "2 matches",
          app.match_label.cget("text"))

    app.case_var.set(True)
    app.find_var.set("quickstopok")
    app.update_match_count()
    check("case-sensitive finds none", app.match_label.cget("text") == "0 matches",
          app.match_label.cget("text"))
    app.case_var.set(False)

    app.find_var.set("Zone")
    app.word_var.set(True)
    app.update_match_count()
    whole = app.match_label.cget("text")
    app.word_var.set(False)
    app.update_match_count()
    partial = app.match_label.cget("text")
    check("whole-word narrows the match count", whole != partial, f"{whole} vs {partial}")

    app.find_var.set("QuickStopOK")
    app.find_next()
    root.update()
    check("find next selects a match", bool(app.input_pane.text.tag_ranges("sel")))
    check("selection is the search term",
          app.input_pane.text.get("sel.first", "sel.last") == "QuickStopOK",
          app.input_pane.text.get("sel.first", "sel.last"))

    app.repl_var.set("QuickStopOKX")
    app.replace_all()
    root.update()
    check("replace all reaches the output",
          app.current_output.count("QuickStopOKX") == 2,
          app.current_output.count("QuickStopOKX"))
    check("replace all adds no newlines", "\n" not in app.current_output)

    section("Find history dropdown")
    app.find_var.set("AlphaTerm"); app.find_next()
    app.find_var.set("BetaTerm"); app.find_next()
    root.update()
    values = list(app.find_combo.cget("values"))
    check("most recent first", values[0] == "BetaTerm", values[:3])
    app.find_var.set("AlphaTerm"); app.find_next()
    values = list(app.find_combo.cget("values"))
    check("re-use moves to front without duplicating",
          values[0] == "AlphaTerm" and values.count("AlphaTerm") == 1, values[:3])
    app.find_var.set(""); app.find_next()
    check("empty term not recorded", "" not in app.find_combo.cget("values"))
    for i in range(30):
        app.find_var.set(f"term{i}")
        app.find_next()
    check("history capped at 20", len(app.find_combo.cget("values")) == 20,
          len(app.find_combo.cget("values")))
    check("Down arrow opens the dropdown",
          "Post" in str(root.tk.call("bind", "TCombobox", "<Down>")))

    section("Highlight all")
    app.set_input_text("XIC(Pump_Run)OTE(Pump_Run);XIC(Other)OTE(Pump_Run);")
    app.do_convert(reformat=True)
    app.hilite_var.set(True)
    app.find_var.set("Pump_Run")
    app.update_match_count()
    root.update()
    ranges = app.input_pane.text.tag_ranges(converter.TAG_FIND_ALL)
    check("all occurrences tagged", len(ranges) // 2 == 3, len(ranges) // 2)

    app.find_next()
    root.update()
    sel = app.input_pane.text.tag_ranges("sel")
    check("active match still uses the blue selection", len(sel) == 2, len(sel))
    check("selection sits on a highlighted occurrence",
          app.input_pane.text.get("sel.first", "sel.last") == "Pump_Run",
          app.input_pane.text.get("sel.first", "sel.last"))
    check("sel has priority over the grey tag",
          app.input_pane.text.tag_names().index("sel")
          > app.input_pane.text.tag_names().index(converter.TAG_FIND_ALL))

    before = app.input_pane.get()
    app.repl_var.set("Pump_Go")
    app.replace_one()
    root.update()
    after = app.input_pane.get()
    check("Replace changes exactly one occurrence",
          after.count("Pump_Go") == 1 and after.count("Pump_Run") == 2,
          f"{after.count('Pump_Go')} replaced, {after.count('Pump_Run')} left")

    app.hilite_var.set(False)
    app.refresh_find_highlight()
    root.update()
    check("unchecking clears the grey highlight in the input pane",
          len(app.input_pane.text.tag_ranges(converter.TAG_FIND_ALL)) == 0)
    check("unchecking clears the grey highlight in the output pane",
          len(app.output_pane.text.tag_ranges(converter.TAG_FIND_ALL)) == 0)
    app.hilite_var.set(True)

    section("Highlight all reaches the output pane too")
    app.set_input_text("XIC(Pump_Run)OTE(Pump_Run);XIC(Other)OTE(Pump_Run);")
    app.do_convert(reformat=True)
    app.find_var.set("Pump_Run")
    app.update_match_count()
    root.update()
    out_ranges = app.output_pane.text.tag_ranges(converter.TAG_FIND_ALL)
    check("output pane grey-highlights every match", len(out_ranges) // 2 == 3,
          len(out_ranges) // 2)
    check("output highlight covers the right text",
          app.output_pane.text.get(out_ranges[0], out_ranges[1]) == "Pump_Run",
          app.output_pane.text.get(out_ranges[0], out_ranges[1]))
    check("output pane has no blue selection",
          len(app.output_pane.text.tag_ranges("sel")) == 0)

    # The fixture is two rungs, so: 3x Pump_Run, 2x OTE, and 2x EOR in the output.
    # A term that exists in only one format highlights in only one pane.
    app.find_var.set("EOR")
    app.update_match_count()
    root.update()
    check("ASCII-only term highlights in the output pane only",
          len(app.output_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2 == 2
          and len(app.input_pane.text.tag_ranges(converter.TAG_FIND_ALL)) == 0,
          (len(app.output_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2,
           len(app.input_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2))

    app.find_var.set(";")
    app.update_match_count()
    root.update()
    check("Neutral-only term highlights in the input pane only",
          len(app.input_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2 == 2
          and len(app.output_pane.text.tag_ranges(converter.TAG_FIND_ALL)) == 0,
          (len(app.input_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2,
           len(app.output_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2))

    app.find_var.set("OTE")
    app.update_match_count()
    root.update()
    check("a term in both formats highlights in both panes",
          len(app.input_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2 == 2
          and len(app.output_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2 == 2,
          (len(app.input_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2,
           len(app.output_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2))

    # Highlighting must survive a re-conversion, which rebuilds the pane text.
    app.find_var.set("Pump_Run")
    app.update_match_count()
    app.do_convert(reformat=True)
    root.update()
    check("output highlight survives a re-conversion",
          len(app.output_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2 == 3,
          len(app.output_pane.text.tag_ranges(converter.TAG_FIND_ALL)) // 2)

    check("emptying the Find field clears both panes",
          (app.find_var.set(""),
           len(app.input_pane.text.tag_ranges(converter.TAG_FIND_ALL))
           + len(app.output_pane.text.tag_ranges(converter.TAG_FIND_ALL)))[1] == 0)

    # ------------------------------------------------------- double-click
    section("Double-click selects one token, not the whole rung")
    app.set_input_text("XIC(SafetyZone[2].QuickStopOK)OTE(_Drive1:I.Ready);")
    app.do_convert()
    root.update()
    body = app.input_pane.get()

    def word_at(substring, offset=0):
        col = body.index(substring) + offset
        span = app.input_pane.select_word_at(1, col)
        return body[span[0]:span[1]] if span else None

    check("mnemonic alone", word_at("XIC") == "XIC", word_at("XIC"))
    check("does not swallow the rung", word_at("OTE") == "OTE", word_at("OTE"))
    # Square brackets are delimiters by request, so a subscripted tag selects in
    # three pieces: base name, subscript, member path.
    check("base tag name up to the subscript",
          word_at("SafetyZone") == "SafetyZone",
          word_at("SafetyZone"))
    check("array subscript is its own token", word_at("2].") == "2", word_at("2]."))
    check("member name after the subscript, without its period",
          word_at("QuickStopOK") == "QuickStopOK", word_at("QuickStopOK"))
    check("period is a delimiter: base of a dotted path",
          word_at("_Drive1") == "_Drive1:I", word_at("_Drive1"))
    check("period is a delimiter: member of a dotted path",
          word_at("Ready") == "Ready", word_at("Ready"))
    check("colon is NOT a delimiter", word_at(":I.") == "_Drive1:I", word_at(":I."))
    check("clicking a bracket selects just it", word_at("[") == "[", word_at("["))
    check("clicking a paren selects just it", word_at("(") == "(", word_at("("))
    check("clicking a period selects just it", word_at(".Q") == ".", word_at(".Q"))

    app.set_input_text("BST XIC Pump_01_Motor.Run_Cmd_PB ONS")
    app.do_convert()
    root.update()
    body = app.input_pane.get()
    check("ASCII: middle of a dotted tag selects up to the period",
          word_at("Motor") == "Pump_01_Motor", word_at("Motor"))
    check("ASCII: member after the period", word_at("Cmd") == "Run_Cmd_PB",
          word_at("Cmd"))

    app.set_input_text("SOR CPT Dest \"A / (B *100)\" EOR")
    app.do_convert()
    root.update()
    body = app.input_pane.get()
    check("quote is a delimiter", word_at("A /") == "A", word_at("A /"))
    check("space-separated token", word_at("EOR") == "EOR", word_at("EOR"))

    check("double-click event selects, not the whole line",
          app.input_pane._on_double_click(
              type("E", (), {"x": 5, "y": 5})()) == "break")

    # ---------------------------------------------------- Ctrl+Left / Right
    section("Ctrl+Left/Right stop at the same word boundaries as double-click")

    def jumps(pane, start, forward, count):
        """Columns or indexes visited by `count` Ctrl+Arrow presses."""
        seen, index = [], start
        for _ in range(count):
            index = (pane.next_word_end if forward else pane.prev_word_start)(index)
            seen.append(index)
        return seen

    pane = app.input_pane
    app.set_input_text("BST XIC Pump_01_Motor.HMI_Start_PB ONS")
    app.do_convert()
    root.update()
    body = pane.get()
    ends = [f"1.{body.index(w) + len(w)}"
            for w in ("BST", "XIC", "Pump_01_Motor", "HMI_Start_PB", "ONS")]
    check("ASCII: Ctrl+Right stops at each word end, the period included",
          jumps(pane, "1.0", True, 5) == ends, jumps(pane, "1.0", True, 5))
    starts = [f"1.{body.index(w)}"
              for w in ("ONS", "HMI_Start_PB", "Pump_01_Motor", "XIC", "BST")]
    check("ASCII: Ctrl+Left stops at each word start, the period included",
          jumps(pane, "1.end", False, 5) == starts, jumps(pane, "1.end", False, 5))

    app.set_input_text("XIC(Recipe[2].Enable)OTE(Local:2:O.Data);\nNOP();")
    app.do_convert()
    root.update()
    body = pane.get().split("\n")[0]
    ends = [f"1.{body.index(w) + len(w)}"
            for w in ("XIC", "Recipe", "2]", "Enable", "OTE", "Local:2:O", "Data")]
    ends[2] = f"1.{body.index('2]') + 1}"
    check("Neutral: Ctrl+Right stops inside the rung, not at its end",
          jumps(pane, "1.0", True, 7) == ends, jumps(pane, "1.0", True, 7))
    check("Ctrl+Right crosses a line break to the next word",
          pane.next_word_end("1.end") == "2.3", pane.next_word_end("1.end"))
    check("Ctrl+Left crosses a line break to the previous word",
          pane.prev_word_start("2.0") == f"1.{body.index('Data')}",
          pane.prev_word_start("2.0"))
    check("Ctrl+Right at the very end stays put",
          pane.next_word_end("end-1c") == pane.text.index("end-1c"))
    check("Ctrl+Left at the very start stays put", pane.prev_word_start("1.0") == "1.0")

    # The real key bindings, in both panes (the output pane is read-only).
    for which in (app.input_pane, app.output_pane):
        text = which.text
        text.focus_force()
        root.update()
        text.tag_remove("sel", "1.0", "end")
        text.mark_set("insert", "1.0")
        text.event_generate("<Control-Right>")
        text.event_generate("<Control-Right>")
        root.update()
        moved = text.index("insert")
        text.event_generate("<Control-Left>")          # back to the start of Recipe
        root.update()
        back = text.index("insert")
        text.event_generate("<Control-Shift-Right>")
        root.update()
        sel = text.tag_ranges("sel")
        picked = text.get(sel[0], sel[1]) if sel else ""
        text.event_generate("<Control-Shift-Right>")
        root.update()
        sel = text.tag_ranges("sel")
        grown = text.get(sel[0], sel[1]) if sel else ""
        text.event_generate("<Control-Left>")
        root.update()
        cleared = not text.tag_ranges("sel")
        name = "input" if which is app.input_pane else "output"
        first = which.get().split("\n")[0]
        check(f"{name} pane: Ctrl+Right twice lands after the second word",
              moved == "1.10", f"{moved} in {first!r}")
        check(f"{name} pane: Ctrl+Left lands on the start of that word",
              back == "1.4", back)
        check(f"{name} pane: Ctrl+Shift+Right from a word start selects just it",
              picked == "Recipe", repr(picked))
        check(f"{name} pane: a second Ctrl+Shift+Right grows the selection",
              grown == "Recipe[2", repr(grown))
        check(f"{name} pane: Ctrl+Left without Shift clears the selection", cleared)

    # Double-click, then Ctrl+Shift+Right grows the selection from the word start.
    app.set_input_text("XIC(Pump_01_Motor.HMI_Start_PB)OTE(Run);")
    app.do_convert()
    root.update()
    pane.text.focus_force()
    body = pane.get()
    x, y, _w, _h = pane.text.bbox(f"1.{body.index('Motor')}")
    pane._on_double_click(type("E", (), {"x": x + 1, "y": y + 1})())
    pane.text.event_generate("<Control-Shift-Right>")
    root.update()
    sel = pane.text.tag_ranges("sel")
    check("double-click then Ctrl+Shift+Right extends from the word start",
          sel and pane.text.get(sel[0], sel[1]) == "Pump_01_Motor.HMI_Start_PB",
          pane.text.get(sel[0], sel[1]) if sel else None)

    # ------------------------------------------------------ Ctrl+Up / Down
    section("Ctrl+Up/Down jump from rung to rung, skipping comment lines")
    pane = app.input_pane
    pane.set("XIC(A)OTE(B);\n// note for rung 1\n// second line\nXIC(C)OTE(D);\nNOP();")
    root.update()
    check("Ctrl+Down from mid-rung goes to the next rung's start",
          pane.next_rung_start("1.5") == "4.0", pane.next_rung_start("1.5"))
    check("Ctrl+Down from a comment line goes to its rung",
          pane.next_rung_start("2.3") == "4.0", pane.next_rung_start("2.3"))
    check("Ctrl+Down on the last rung goes to the end of the text",
          pane.next_rung_start("5.0") == "5.6", pane.next_rung_start("5.0"))
    check("Ctrl+Up from mid-rung goes to the start of this rung",
          pane.prev_rung_start("4.7") == "4.0", pane.prev_rung_start("4.7"))
    check("Ctrl+Up from a rung's start skips the comments to the rung above",
          pane.prev_rung_start("4.0") == "1.0", pane.prev_rung_start("4.0"))
    check("Ctrl+Up from a comment line goes to the rung above",
          pane.prev_rung_start("3.4") == "1.0", pane.prev_rung_start("3.4"))
    check("Ctrl+Up at the top stays put", pane.prev_rung_start("1.0") == "1.0")

    app.wrap_var.set(True)
    app.apply_wrap()
    pane.set("XIC(A)" * 60 + "OTE(B);\nXIC(C)OTE(D);")
    root.update()
    check("a wrapped rung is passed in one jump",
          pane.next_rung_start("1.0") == "2.0", pane.next_rung_start("1.0"))

    app.set_input_text("XIC(A)OTE(B);XIC(C)OTE(D);NOP();")
    app.do_convert(reformat=True)
    root.update()
    for which in (app.input_pane, app.output_pane):
        text = which.text
        name = "input" if which is app.input_pane else "output"
        text.focus_force()
        root.update()
        text.tag_remove("sel", "1.0", "end")
        text.mark_set("insert", "1.2")
        text.event_generate("<Control-Down>")
        root.update()
        down = text.index("insert")
        text.event_generate("<Control-Shift-Down>")
        root.update()
        sel = text.tag_ranges("sel")
        picked = text.get(sel[0], sel[1]) if sel else ""
        text.event_generate("<Control-Up>")
        root.update()
        up = text.index("insert")
        check(f"{name} pane: Ctrl+Down key moves to the next rung", down == "2.0", down)
        check(f"{name} pane: Ctrl+Shift+Down selects that whole rung",
              picked == which.get().split("\n")[1] + "\n", repr(picked))
        check(f"{name} pane: Ctrl+Up key goes back a rung and clears the selection",
              up == "2.0" and not text.tag_ranges("sel"), up)

    # ------------------------------------------------------------ Ctrl+Shift+F
    section("Ctrl+Shift+F puts the selection in the Find field")
    app.set_input_text(converter.CANON_NEUTRAL)
    app.do_convert(reformat=True)
    root.update()
    app.find_var.set("previous term")
    pane = app.input_pane
    start = pane.text.search("QuickStopOK", "1.0", "end")
    pane.text.tag_remove("sel", "1.0", "end")
    pane.text.tag_add("sel", start, f"{start}+11c")
    pane.text.focus_force()
    root.update()
    pane.text.event_generate("<Control-Shift-F>")
    root.update()
    check("selected text goes into the Find field", app.find_var.get() == "QuickStopOK",
          app.find_var.get())
    check("the Find field gets the keyboard focus",
          str(root.tk.call("focus", "-lastfor", root)) == str(app.find_entry),
          root.tk.call("focus", "-lastfor", root))
    check("the field's text is selected, as with Ctrl+F",
          app.find_entry.selection_present()
          and app.find_entry.index("sel.first") == 0
          and app.find_entry.index("sel.last") == len("QuickStopOK"))
    check("the match count follows", app.match_label.cget("text") == "2 matches",
          app.match_label.cget("text"))

    out = app.output_pane.text
    start = out.search("ResetLock", "1.0", "end")
    pane.text.tag_remove("sel", "1.0", "end")
    out.tag_remove("sel", "1.0", "end")
    out.tag_add("sel", start, f"{start}+9c")
    out.focus_force()
    root.update()
    out.event_generate("<Control-Shift-F>")
    root.update()
    check("works from the output pane too", app.find_var.get() == "ResetLock",
          app.find_var.get())

    start = pane.text.search("EStopsOK", "1.0", "end")
    pane.text.tag_add("sel", start, f"{start}+8c")
    out.focus_force()
    root.update()
    out.event_generate("<Control-Shift-F>")
    root.update()
    both = bool(pane.text.tag_ranges("sel")) and bool(out.tag_ranges("sel"))
    check("with a selection in each pane, the focused pane's wins",
          both and app.find_var.get() == "ResetLock",
          f"both={both} find={app.find_var.get()!r}")
    pane.text.focus_force()
    root.update()
    pane.text.event_generate("<Control-Shift-F>")
    root.update()
    check("... and from the other pane, that pane's",
          app.find_var.get() == "EStopsOK", app.find_var.get())
    pane.text.tag_remove("sel", "1.0", "end")
    out.tag_remove("sel", "1.0", "end")
    app.find_var.set("ResetLock")

    out.tag_remove("sel", "1.0", "end")
    pane.text.tag_add("sel", "1.0", "2.5")
    pane.text.focus_force()
    root.update()
    pane.text.event_generate("<Control-Shift-F>")
    root.update()
    check("a selection over several lines leaves the Find field alone",
          app.find_var.get() == "ResetLock", app.find_var.get())

    pane.text.tag_remove("sel", "1.0", "end")
    pane.text.focus_force()
    root.update()
    pane.text.event_generate("<Control-Shift-F>")
    root.update()
    check("with nothing selected it acts like Ctrl+F",
          app.find_var.get() == "ResetLock"
          and str(root.tk.call("focus", "-lastfor", root)) == str(app.find_entry))
    app.find_var.set("")

    # ---------------------------------------------------------------- version
    section("Version number")
    import re as re_
    version = converter.__version__
    check("version is MAJOR.MINOR.PATCH",
          re_.fullmatch(r"\d+\.\d+\.\d+", version) is not None, version)
    check("window title shows the version", root.title().endswith(" " + version),
          root.title())
    about = app.about_text()
    check("About shows the version", f"Version {version}" in about, about[:80])
    check("About cites RM014E pp. 211-222, not RM014D",
          "1756-RM014E-EN-P pp. 211-222" in about and "RM014D" not in about, about)
    info_path = os.path.join(os.path.dirname(os.path.abspath(converter.__file__)),
                             "version_info.txt")
    info = open(info_path, encoding="utf-8").read()
    numbers = tuple(int(n) for n in version.split(".")) + (0,)
    check("version_info.txt FileVersion matches",
          f"StringStruct('FileVersion', '{version}')" in info)
    check("version_info.txt ProductVersion matches",
          f"StringStruct('ProductVersion', '{version}')" in info)
    check("version_info.txt filevers and prodvers match",
          f"filevers={numbers}" in info and f"prodvers={numbers}" in info, numbers)
    source = open(converter.__file__, encoding="utf-8").read()
    stale = [line.strip() for line in source.splitlines()
             if "RM014D" in line and ("print(" in line or "f\"" in line)]
    check("no printed or displayed text cites RM014D", not stale, stale)

    # ------------------------------------------------------------- layout rows
    section("Three rows: toolbar, Find & Replace, options")
    import tkinter.ttk as ttk_rows

    def boxes_in(frame):
        found = []
        for w in frame.pack_slaves():
            if isinstance(w, ttk_rows.Checkbutton):
                found.append(str(w.cget("text")))
            elif isinstance(w, ttk_rows.Frame):
                found.extend(boxes_in(w))
        return found

    root.update()
    rows = [w for w in app.pack_slaves() if w in (app.toolbar, app.findbar, app.optionsbar)]
    check("rows are packed toolbar, find bar, options", rows ==
          [app.toolbar, app.findbar, app.optionsbar], rows)
    check("no checkboxes left on the toolbar", boxes_in(app.toolbar) == [],
          boxes_in(app.toolbar))
    check("no checkboxes left on the find bar", boxes_in(app.findbar) == [],
          boxes_in(app.findbar))
    want = ["Batch Replace", "Word wrap", "Sync scroll", "Highlight all", "Case-sensitive",
            "Whole word", "Include comments"]
    check("options row holds all seven checkboxes in order",
          boxes_in(app.optionsbar) == want, boxes_in(app.optionsbar))
    check("options row is on screen below the find bar",
          app.optionsbar.winfo_ismapped()
          and app.optionsbar.winfo_y() > app.findbar.winfo_y() > app.toolbar.winfo_y(),
          (app.toolbar.winfo_y(), app.findbar.winfo_y(), app.optionsbar.winfo_y()))

    # Find & Replace stays up: no button hides it, and neither does Esc.
    def button_texts(frame):
        return [str(w.cget("text")) for w in frame.pack_slaves()
                if isinstance(w, ttk_rows.Button)]

    check("no Find & Replace button on the toolbar",
          "Find & Replace" not in button_texts(app.toolbar), button_texts(app.toolbar))
    check("no close button on the find bar",
          button_texts(app.findbar) == ["↔", "Find next", "Replace", "Replace all"],
          button_texts(app.findbar))
    app.set_input_text(converter.CANON_NEUTRAL)
    app.do_convert(reformat=True)
    app.find_var.set("QuickStopOK")
    root.update()
    for name, combo in (("Find", app.find_combo), ("Replace", app.repl_combo)):
        combo.focus_force()
        root.update()
        combo.event_generate("<Escape>")
        root.update()
        check(f"Esc in the {name} field goes back to the input pane",
              str(root.tk.call("focus", "-lastfor", root)) == str(app.input_pane.text))
    app.output_pane.text.focus_force()
    root.update()
    app.output_pane.text.event_generate("<Escape>")
    root.update()
    check("Esc anywhere else leaves the focus alone",
          str(root.tk.call("focus", "-lastfor", root)) == str(app.output_pane.text))
    check("Esc leaves the bar, its options, its text and the highlights",
          app.findbar.winfo_ismapped() and app.find_options.winfo_ismapped()
          and app.find_var.get() == "QuickStopOK"
          and len(app.input_pane.text.tag_ranges(converter.TAG_FIND_ALL)) > 0)
    app.input_pane.text.focus_force()
    root.update()
    app.input_pane.text.event_generate("<Control-f>")
    root.update()
    check("Ctrl+F goes to the Find field and selects its text",
          str(root.tk.call("focus", "-lastfor", root)) == str(app.find_entry)
          and app.find_entry.selection_present())
    app.find_var.set("")

    # ------------------------------------------------------- swap find/replace
    section("↔ swaps the Find and Replace text")
    slaves = app.findbar.pack_slaves()
    check("↔ sits right after the Replace field",
          slaves.index(app.swap_fields_button) == slaves.index(app.repl_combo) + 1,
          [str(w.cget("text")) if "text" in w.keys() else w.winfo_class() for w in slaves])
    app.set_input_text(converter.CANON_NEUTRAL)
    app.do_convert(reformat=True)
    root.update()
    app.find_var.set("QuickStopOK")
    app.repl_var.set("ResetLock")
    app.swap_fields_button.invoke()
    root.update()
    check("Find gets the Replace text", app.find_var.get() == "ResetLock", app.find_var.get())
    check("Replace gets the Find text", app.repl_var.get() == "QuickStopOK", app.repl_var.get())
    expected = sum(1 for _ in app._matches(app._pattern(), app.input_pane.get()))
    check("the match count follows the new Find text",
          app.match_label.cget("text") == f"{expected} match{'' if expected == 1 else 'es'}",
          app.match_label.cget("text"))
    app.swap_fields_button.invoke()
    check("swapping twice restores both fields",
          (app.find_var.get(), app.repl_var.get()) == ("QuickStopOK", "ResetLock"))
    app.repl_var.set("")
    app.swap_fields_button.invoke()
    check("an empty Replace field swaps too",
          (app.find_var.get(), app.repl_var.get()) == ("", "QuickStopOK"))
    app.find_var.set("")
    app.repl_var.set("")

    # The hover hint: show() opens a small window with the text, hide() removes it.
    hint = app.swap_fields_hint
    hint.show()
    root.update()
    shown = hint.window is not None and any(
        str(w.cget("text")) == "Swap the Find and Replace text"
        for w in hint.window.winfo_children())
    check("hovering ↔ shows what it does", shown)
    hint.hide()
    root.update()
    check("leaving ↔ removes the hint", hint.window is None)
    hint._schedule()
    hint.hide()
    check("leaving before the delay cancels the hint", hint._job is None and hint.window is None)

    # ----------------------------------------------------------- accelerators
    section("Alt accelerators")
    import tkinter.ttk as ttk_
    labels = {}
    for frame in (app.toolbar, app.findbar, app.optionsbar, app.find_options):
        for w in frame.winfo_children():
            if isinstance(w, (ttk_.Button, ttk_.Checkbutton)):
                try:
                    labels[str(w.cget("text"))] = int(w.cget("underline"))
                except Exception:
                    pass
    for text, (letter, idx) in {
        "Copy output (Studio-safe, 1 line)": ("C", 0),
        "Copy input (1 line)": ("T", 9),
        "⇄ Swap": ("S", 2),
        "Format rungs": ("F", 0),
        "Word wrap": ("W", 0),
        "Find next": ("D", 3),
        "Replace": ("R", 0),
        "Replace all": ("A", 8),
    }.items():
        got = labels.get(text)
        check(f"underline on {text!r} marks {letter}",
              got == idx and text[idx].upper() == letter,
              f"index={got}")

    app.set_input_text(converter.CANON_NEUTRAL)
    app.do_convert(reformat=True)
    root.update()
    app.input_pane.text.focus_set()

    wrap_before = app.wrap_var.get()
    app.input_pane.text.event_generate("<Alt-w>")
    root.update()
    check("Alt+W toggles word wrap", app.wrap_var.get() != wrap_before,
          app.wrap_var.get())
    app.input_pane.text.event_generate("<Alt-w>")
    root.update()
    check("Alt+W toggles back", app.wrap_var.get() == wrap_before)

    app.find_var.set("QuickStopOK")
    app.input_pane.text.tag_remove("sel", "1.0", "end")
    app.input_pane.text.mark_set("insert", "1.0")
    app.input_pane.text.event_generate("<Alt-d>")
    root.update()
    check("Alt+D runs Find next", bool(app.input_pane.text.tag_ranges("sel")))

    app.input_pane.text.event_generate("<Alt-s>")
    root.update()
    check("Alt+S runs Swap", app.detect_label.cget("text") == "ASCII detected",
          app.detect_label.cget("text"))

    app.input_pane.text.event_generate("<Alt-c>")
    root.update()
    check("Alt+C copies output", root.clipboard_get() == app.current_output)

    before_len = len(app.input_pane.get())
    app.input_pane.text.event_generate("<Alt-f>")
    root.update()
    check("Alt+F does not type an 'f' into the pane",
          len(app.input_pane.get()) <= before_len + 1)

    # ------------------------------------------------------ syntax colouring
    section("Syntax colouring")
    app.set_input_text(
        'CPT Drive1.Status.Current "_Drive1:I.Out / (Drive1.MotorFLA *100)" EOR '
        'SOR BST XIC Zone[2].QStop NXB Example_Aoi_1 Tag_A BND TON T1 5000 0 EOR'
    )
    app.do_convert(reformat=True)
    root.update()
    for pane, name in ((app.input_pane, "input"), (app.output_pane, "output")):
        check(f"{name}: instruction tagged", tags_at(pane, "CPT") == ["instruction"],
              tags_at(pane, "CPT"))
        check(f"{name}: AOI tagged", tags_at(pane, "Example_Aoi_1") == ["aoi"],
              tags_at(pane, "Example_Aoi_1"))
        check(f"{name}: literal tagged", tags_at(pane, "5000") == ["literal"],
              tags_at(pane, "5000"))
    check("plain tag left uncoloured", tags_at(app.output_pane, "Tag_A") == [],
          tags_at(app.output_pane, "Tag_A"))
    check("expression tagged", tags_at(app.input_pane, "MotorFLA") == ["expression"],
          tags_at(app.input_pane, "MotorFLA"))

    section("Syntax colour settings")
    defaults = converter.DEFAULT_SYNTAX_COLORS
    check("default palette intact",
          defaults["rung"] == "#5F5E5A" and defaults["branch"] == "#534AB7"
          and defaults["instruction"] == "#185FA5" and defaults["literal"] == "#3B6D11")
    app.syntax_colors["instruction"] = "#AA0000"
    app._apply_syntax_colors(persist=False)
    root.update()
    check("recolour applies live to both panes",
          str(app.input_pane.text.tag_cget("instruction", "foreground")) == "#AA0000"
          and str(app.output_pane.text.tag_cget("instruction", "foreground")) == "#AA0000")

    win = app.open_color_settings()
    root.update()
    swatches = [w for w in win.winfo_children()[0].winfo_children()
                if isinstance(w, tk.Label)]
    check("dialog shows one swatch per category",
          len(swatches) == len(converter.SYNTAX_CATEGORIES), len(swatches))
    win.destroy()
    root.update()

    saved_path = converter.settings_path()
    had_settings = os.path.exists(saved_path)
    backup = open(saved_path, encoding="utf-8").read() if had_settings else None
    try:
        check("palette saves", converter.save_syntax_colors(app.syntax_colors) is True)
        check("palette reloads",
              converter.load_syntax_colors()["instruction"] == "#AA0000")
        with open(saved_path, "w", encoding="utf-8") as fh:
            fh.write('{"syntax_colors": {"rung": "not-a-colour", "x": "#fff"}}')
        check("malformed settings fall back to defaults",
              converter.load_syntax_colors() == defaults)
        os.remove(saved_path)
        check("missing settings fall back to defaults",
              converter.load_syntax_colors() == defaults)
    finally:
        if backup is not None:
            with open(saved_path, "w", encoding="utf-8") as fh:
                fh.write(backup)
        elif os.path.exists(saved_path):
            os.remove(saved_path)

    # ------------------------------------------------------- failure handling
    section("A failed conversion never leaves stale output")
    swallowed = []
    real_reporter = root.report_callback_exception
    root.report_callback_exception = lambda e, v, t: swallowed.append(e.__name__)

    app.set_input_text("XIC(Good_Tag)OTE(Also_Good);")
    app.do_convert(reformat=True)
    root.update()
    good_pane, good_clip = app.output_pane.get(), app.current_output

    app.set_input_text("[" * 1200 + "XIC(bad)" + "]" * 1200 + ";")
    root.after(0, app.do_convert)
    root.update()

    check("nothing escapes the Tk callback", swallowed == [], swallowed)
    check("output pane cleared", app.output_pane.get() == "")
    check("current_output cleared", app.current_output == "")
    check("not showing stale output",
          app.output_pane.get() != good_pane and app.current_output != good_clip)
    check("error banner shown", app.warn_label.winfo_ismapped() == 1)
    check("banner uses error styling", str(app.warn_label.cget("bg")) == "#ffd9d9",
          app.warn_label.cget("bg"))
    check("detect label says failed",
          app.detect_label.cget("text") == "Conversion failed",
          app.detect_label.cget("text"))
    check("last_error recorded", bool(app.last_error))

    root.clipboard_clear(); root.clipboard_append("SENTINEL"); root.update()
    app.copy_output()
    root.update()
    check("copy refuses rather than giving stale rungs",
          root.clipboard_get() == "SENTINEL", root.clipboard_get()[:30])
    check("copy explains why",
          "conversion failed" in app.status.cget("text").lower(),
          app.status.cget("text")[:60])

    for label, text in (("5000 unclosed '['", "[" * 5000 + "XIC(a);"),
                        ("deep BST", "BST " * 1200 + "XIC a EOR")):
        app.set_input_text(text)
        root.after(0, app.do_convert)
        root.update()
        check(f"{label} refused cleanly",
              app.current_output == "" and bool(app.last_error))

    app.set_input_text("XIC(Recovered)OTE(Fine);")
    app.do_convert(reformat=True)
    root.update()
    check("recovers after a failure",
          app.current_output == "XIC Recovered OTE Fine EOR", app.current_output)
    check("last_error cleared", app.last_error is None)
    check("error banner gone", app.warn_label.winfo_ismapped() == 0)

    depth = converter.MAX_BRANCH_DEPTH - 1
    app.set_input_text("[" * depth + "XIC(a)" + "]" * depth + ";")
    app.do_convert()
    root.update()
    check(f"nesting at depth {depth} still converts",
          app.current_output.count("BST") == depth and app.last_error is None,
          app.current_output.count("BST"))

    root.report_callback_exception = real_reporter

    section("Warnings stay distinct from errors")
    app.set_input_text("SOR EXAMPLE_AOI Tag_A EOR")
    app.do_convert()
    root.update()
    check("AOI warning banner shows", app.warn_label.winfo_ismapped() == 1)
    check("AOI warning is amber, not red",
          str(app.warn_label.cget("bg")) == "#fff4c2", app.warn_label.cget("bg"))
    check("AOI warning is not a failure", app.last_error is None)
    check("AOI token preserved", "EXAMPLE_AOI(Tag_A)" in app.current_output,
          app.current_output)

    section("Tag-shaped AOI after a one-operand instruction")
    app.set_input_text("XIC Tag_A OTE Tag_B EOR SOR XIC Motor_On Example_Aoi_1 Tag_A Tag_B EOR")
    app.do_convert(reformat=True)
    root.update()
    check("AOI split off, not folded into XIC",
          app.current_output == "XIC(Tag_A)OTE(Tag_B);XIC(Motor_On)Example_Aoi_1(Tag_A,Tag_B);",
          app.current_output)
    check("input pane draws the AOI red", tags_at(app.input_pane, "Example_Aoi_1") == ["aoi"],
          tags_at(app.input_pane, "Example_Aoi_1"))
    check("output pane draws the AOI red", tags_at(app.output_pane, "Example_Aoi_1") == ["aoi"],
          tags_at(app.output_pane, "Example_Aoi_1"))
    banner = app.warn_label.cget("text")
    check("banner names the rung and AOI_INSTRUCTIONS",
          app.warn_label.winfo_ismapped() == 1 and "Rung 1: XIC takes 1 operand" in banner
          and "AOI_INSTRUCTIONS" in banner, banner[:120])
    check("still a warning, not a failure",
          app.last_error is None and str(app.warn_label.cget("bg")) == "#fff4c2",
          app.warn_label.cget("bg"))
    app.set_input_text("TON T1 5000 0 Example_Aoi_1 Tag_A EOR")
    app.do_convert(reformat=True)
    root.update()
    check("AOI split off after TON's three operands",
          app.current_output == "TON(T1,5000,0)Example_Aoi_1(Tag_A);"
          and tags_at(app.input_pane, "Example_Aoi_1") == ["aoi"]
          and "Rung 0: TON takes 3 operands" in app.warn_label.cget("text"),
          app.current_output)

    section("Detection edge cases")
    app.set_input_text("just some prose")
    app.do_convert()
    root.update()
    check("unrecognized input", app.detect_label.cget("text") == "Unrecognized",
          app.detect_label.cget("text"))
    app.set_input_text("")
    app.do_convert()
    root.update()
    check("empty input shows em dash", app.detect_label.cget("text") == "—")
    check("clear empties both panes",
          app.input_pane.get() == "" and app.current_output == "")

    # ---------------------------------------------------------- rung comments
    section("Rung comments from a Studio scrap file (.shs)")
    tmp = tempfile.mkdtemp(prefix="rungconv-test-")
    try:
        src = os.path.join(tmp, "three rungs.shs")
        with open(src, "wb") as fh:
            fh.write(converter.SHS_FIXTURE)
        check("loads a .shs", app.load_path(src) is True)
        root.update()
        lines = app.input_pane.get().split("\n")
        check("comment lines sit above their rung",
              lines[1] == "// ********" and lines[5] == "NOP();"
              and lines[6] == "// RESET ON THE FALLING EDGE.", lines[:8])
        check("status counts rungs and comments",
              "3 rung(s) and 2 comment(s)" in app.status.cget("text"),
              app.status.cget("text")[:60])
        for pane, name in ((app.input_pane, "input"), (app.output_pane, "output")):
            check(f"{name}: comment coloured", tags_at(pane, "AREA 1") == ["comment"],
                  tags_at(pane, "AREA 1"))
        check("comments are dark green by default",
              str(app.input_pane.text.tag_cget("comment", "foreground")).lower()
              == converter.DEFAULT_SYNTAX_COLORS["comment"].lower() == "#1b5e20")
        check("output pane shows the comments too",
              "// AREA 1 SAFETY GATE" in app.output_pane.get())

        app.input_pane._redraw_gutter()
        root.update()
        gutter = app.input_pane.gutter
        nums = [gutter.itemcget(i, "text") for i in gutter.find_all()]
        check("gutter numbers rungs only, skipping comment lines",
              nums == ["0", "1", "2"], nums)
        nop_y = app.input_pane.text.dlineinfo("6.0")[1]
        one = [i for i in gutter.find_all() if gutter.itemcget(i, "text") == "1"]
        check("rung 1's number is beside NOP(), not its comment",
              one and abs(gutter.coords(one[0])[1] - nop_y) < 2)

        check("copied output carries no comments",
              "//" not in app.current_output and "AREA" not in app.current_output)
        check("copied input carries no comments",
              "//" not in app.current_input_single and "\n" not in app.current_input_single)

        out = os.path.join(tmp, "saved.shs")
        check("saves a .shs", app.save_shs_to(out) is True)
        check("unchanged rungs save byte for byte",
              open(out, "rb").read() == converter.SHS_FIXTURE)

        section("Find & Replace and comments")
        boxes = [w.cget("text") for w in app.find_options.pack_slaves()
                 if w.winfo_class() == "TCheckbutton"]
        check("Include comments sits right of Whole word",
              "Include comments" in boxes
              and boxes.index("Include comments") == boxes.index("Whole word") + 1, boxes)
        check("Include comments off by default", app.comments_var.get() is False)

        app.case_var.set(False); app.word_var.set(False)
        app.find_var.set("gate")
        app.update_match_count()
        check("comment lines not counted when off",
              app.match_label.cget("text") == "6 matches", app.match_label.cget("text"))
        app.comments_var.set(True); app.update_match_count()
        check("comment lines counted when on",
              app.match_label.cget("text") == "8 matches", app.match_label.cget("text"))
        app.comments_var.set(False); app.update_match_count()
        in_ranges = app.input_pane.text.tag_ranges(converter.TAG_FIND_ALL)
        check("highlight all skips comments when off", len(in_ranges) // 2 == 6,
              len(in_ranges) // 2)

        app.input_pane.text.mark_set("insert", "1.0")
        for _ in range(7):
            app.find_next()
        sel_line = app.input_pane.text.get("sel.first linestart", "sel.first lineend")
        check("find next never lands in a comment when off",
              not sel_line.lstrip().startswith("//"), sel_line[:30])

        app.input_pane.text.tag_remove("sel", "1.0", "end")
        app.input_pane.text.tag_add("sel", "3.17", "3.21")     # GATE in a comment
        check("test selects a real match inside a comment",
              app.input_pane.text.get("sel.first", "sel.last") == "GATE",
              app.input_pane.text.get("sel.first", "sel.last"))
        app.repl_var.set("Door")
        before = app.input_pane.get()
        app.replace_one()
        check("replace never touches a selected comment when off",
              "AREA 1 SAFETY GATE" in app.input_pane.get()
              and app.input_pane.get().count("Gate[1]") == before.count("Gate[1]"))

        app.replace_all()
        root.update()
        text_now = app.input_pane.get()
        check("replace all renames the logic",
              text_now.count("Door[1]") == 6 and "Gate[1]" not in text_now,
              text_now.count("Door[1]"))
        check("replace all leaves comments alone when off",
              "// AREA 1 SAFETY GATE" in text_now and "// GATE 1" in text_now)
        app.save_shs_to(out)
        renamed_rungs, renamed_comments, _ = converter.read_shs(open(out, "rb").read())
        check("saved .shs has renamed rungs and the original comments",
              all("Door[1]" in r for r in renamed_rungs if r != "NOP();")
              and renamed_comments == converter.SHS_FIXTURE_COMMENTS)

        app.comments_var.set(True)
        app.find_var.set("GATE 1"); app.repl_var.set("GATE 2")
        app.replace_all()
        root.update()
        check("replace all edits comments when on", "// GATE 2" in app.input_pane.get())
        app.comments_var.set(False)

        section("Swap keeps comments")
        app.load_path(src)
        app.swap()
        root.update()
        check("swap to ASCII keeps the comment lines",
              app.detect_label.cget("text") == "ASCII detected"
              and "// AREA 1 SAFETY GATE" in app.input_pane.get())
        app.save_shs_to(out)
        check("a .shs saved from the ASCII side is byte for byte",
              open(out, "rb").read() == converter.SHS_FIXTURE)
        app.find_var.set("")

        drag_and_drop_tests(root, app, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    batch_tests(root, app)

    problem_report_tests(root, app)

    section("Large routine and scroll sync")
    app.set_input_text(converter.CANON_NEUTRAL * 12)
    app.do_convert(reformat=True)
    root.update()
    check("120 rungs convert", app.current_output.count("EOR") == 120,
          app.current_output.count("EOR"))
    app.input_pane.text.yview_moveto(0.5)
    root.update()
    iv = app.input_pane.text.yview()[0]
    ov = app.output_pane.text.yview()[0]
    check("input actually scrolled", iv > 0.3, round(iv, 2))
    check("sync scroll moved the partner", abs(ov - iv) < 0.05, (round(iv, 2), round(ov, 2)))
    app.output_pane._redraw_gutter()
    root.update()
    nums = [app.output_pane.gutter.itemcget(i, "text")
            for i in app.output_pane.gutter.find_all()]
    check("gutter renumbers after scrolling",
          nums and nums[0] != "0"
          and nums == [str(int(nums[0]) + k) for k in range(len(nums))],
          nums[:3])


# ----------------------------------------------------------------- batch replace
NEUTRAL_2 = "XIC(VFD_101.Run)OTE(Motor_1);XIC(Motor_1)OTE(Lamp_1);"
ASCII_2 = "XIC VFD_101.Run OTE Motor_1 EOR SOR XIC Motor_1 OTE Lamp_1 EOR"


def batch_tests(root, app):
    """Batch Replace, driven as a user would. The clipboard is put back after."""
    try:
        saved = root.clipboard_get()
    except tk.TclError:
        saved = None
    table = app.batch_table
    real_popup = table._popup
    try:
        root.focus_force()
        batch_layout_tests(root, app, table)
        batch_colour_tests(root, app, table)
        batch_grid_tests(root, app, table)
        batch_menu_tests(root, app, table)
        batch_copy_tests(root, app, table)
        batch_copy_all_tests(root, app, table)
        batch_preview_tests(root, app, table)
        batch_scroll_tests(root, app, table)
        section("Batch Replace: no hidden errors")
        check("no Tk callback raised during the Batch Replace checks",
              app.problem_dialog is None and not os.path.exists(
                  os.path.join(converter.crash_dir(), converter.ERROR_LOG_NAME)))
    finally:
        table._popup = real_popup
        app.case_var.set(False)
        app.word_var.set(False)
        app.comments_var.set(False)
        table._load([])
        app.toggle_batch(False)
        app.find_var.set("")
        root.clipboard_clear()
        if saved is not None:
            root.clipboard_append(saved)
        root.update()


def batch_input(root, app, text):
    app.set_input_text(text)
    app.do_convert(reformat=True)
    root.update()


def batch_grid(root, app, grid):
    app.batch_table._load(grid)
    root.update()


def clip(root):
    try:
        return root.clipboard_get()
    except tk.TclError:
        return ""


def seed_clip(root, text="untouched"):
    root.clipboard_clear()
    root.clipboard_append(text)


def disabled(widget):
    return widget.instate(["disabled"])


def status_of(app):
    return str(app.status.cget("text"))


def shade(root, entry):
    """'white', 'green' or 'yellow': what a Rep cell's background looks like."""
    r, g, b = (v // 257 for v in root.winfo_rgb(entry.cget("bg")))
    if (r, g, b) == (255, 255, 255):
        return "white"
    if g > r and g > b and g > 200:
        return "green"
    if r > 200 and g > 200 and b < g - 20:
        return "yellow"
    return (r, g, b)


def shades(root, table, r):
    return [shade(root, table.cell(r, k)) for k in range(table.n_cols)]


def size(table):
    return table.n_rows, table.n_cols


def batch_layout_tests(root, app, table):
    section("Batch Replace: the checkbox and the layout")
    batch_input(root, app, NEUTRAL_2)
    boxes = app.optionsbar.pack_slaves()
    box = boxes[0]
    check("first widget of the options row is 'Batch Replace'",
          box.cget("text") == "Batch Replace", box.cget("text"))
    check("it sits left of Word wrap",
          boxes[1].cget("text") == "Word wrap" and box.winfo_rootx() < boxes[1].winfo_rootx())
    check("off by default, with no table",
          app.batch_var.get() is False and not table.winfo_ismapped())
    full = app.panes.winfo_height()
    check("the panes have the whole height while it is off",
          abs(full - app.vpanes.winfo_height()) <= 2, (full, app.vpanes.winfo_height()))

    box.invoke()
    settle(root, 0.3)
    check("ticking the box shows the table",
          app.batch_var.get() is True and table.winfo_ismapped() == 1)
    check("the find bar and its options stay while the table is open",
          app.find_options.winfo_ismapped() == 1 and app.findbar.winfo_ismapped() == 1)

    total = app.vpanes.winfo_height()
    check("the table is below the panes",
          table.winfo_rooty() >= app.panes.winfo_rooty() + app.panes.winfo_height())
    check("the table takes half the height", abs(table.winfo_height() - total / 2) <= 12,
          (table.winfo_height(), total))
    left, right = app.input_pane.winfo_rootx(), (app.output_pane.winfo_rootx()
                                                 + app.output_pane.winfo_width())
    check("the table runs from the left of the input to the right of the output",
          abs(table.winfo_rootx() - left) <= 3
          and abs(table.winfo_rootx() + table.winfo_width() - right) <= 3,
          (table.winfo_rootx(), left, table.winfo_width(), right - left))

    check("Copy Input All and Copy Output All, labelled exactly",
          table.copy_input_all_button.cget("text") == "Copy Input All"
          and table.copy_output_all_button.cget("text") == "Copy Output All")
    check("they are in a bar above the grid",
          table.copy_input_all_button.winfo_ismapped() == 1
          and table.copy_input_all_button.winfo_rooty()
          + table.copy_input_all_button.winfo_height() <= table.corner.winfo_rooty())
    check("two rows and two Rep columns by default", size(table) == (2, 2), size(table))
    check("rows are numbered from 0",
          [w.cget("text") for w in table.row_labels] == ["0", "1"])
    check("Rep headings", [w.cget("text") for w in table.rep_headings] == ["Rep1", "Rep2"])
    check("text column headings follow the detected formats",
          [w.cget("text") for w in table.side_headings] == ["Neutral", "ASCII"])
    order = [table.row_labels[0], table.side_headings[0], table.side_headings[1],
             table.rep_headings[0], table.rep_headings[1]]
    xs = [w.winfo_rootx() for w in order]
    check("order is number, input, output, Rep1, Rep2", xs == sorted(xs), xs)
    pair = table.text_cells[0]
    check("a text cell holds only a 'Copy' button and a drawn icon",
          all(sorted(w.winfo_class() for w in c.frame.winfo_children()) == ["Canvas", "TButton"]
              and c.copy_button.cget("text") == "Copy" and c.icon.find_all()
              and not [i for i in c.icon.find_all() if c.icon.type(i) == "text"]
              for c in pair))
    check("Copy is left of the preview icon",
          all(c.copy_button.winfo_rootx() < c.icon.winfo_rootx() for c in pair))

    batch_input(root, app, ASCII_2)
    check("headings swap for ASCII input",
          [w.cget("text") for w in table.side_headings] == ["ASCII", "Neutral"])
    batch_input(root, app, "")
    check("headings read Neutral, ASCII when nothing is detected",
          [w.cget("text") for w in table.side_headings] == ["Neutral", "ASCII"])
    batch_input(root, app, NEUTRAL_2)

    # The sash, and hiding and showing.
    batch_grid(root, app, [["VFD_101"], ["VFD_202"]])
    total = app.vpanes.winfo_height()
    app.vpanes.sashpos(0, round(total * 0.3))
    app.vpanes.event_generate("<ButtonRelease-1>", x=5, y=5)
    root.update()
    tall = table.winfo_height()
    check("the sash can be moved", tall > total * 0.6, (tall, total))
    box.invoke()
    root.update()
    check("unticking hides the table", not table.winfo_ismapped())
    check("and gives the panes the full height back",
          abs(app.panes.winfo_height() - app.vpanes.winfo_height()) <= 2,
          (app.panes.winfo_height(), app.vpanes.winfo_height()))
    box.invoke()
    settle(root, 0.3)
    check("showing again restores the dragged height", abs(table.winfo_height() - tall) <= 4,
          (table.winfo_height(), tall))
    check("and keeps the contents",
          table.value(0, 0) == "VFD_101" and table.value(1, 0) == "VFD_202",
          table.grid_values())
    box.invoke()
    batch_input(root, app, "XIC Horn_9 OTE Lamp_1 EOR")
    box.invoke()
    settle(root, 0.3)
    check("showing the table catches up with input changed while it was hidden",
          shade(root, table.cell(0, 0)) == "yellow"
          and [w.cget("text") for w in table.side_headings] == ["ASCII", "Neutral"],
          (shade(root, table.cell(0, 0)), [w.cget("text") for w in table.side_headings]))
    batch_input(root, app, NEUTRAL_2)
    box.invoke()
    root.update()
    check("and stay once it is closed",
          app.find_options.winfo_ismapped() == 1 and app.findbar.winfo_ismapped() == 1)
    box.invoke()
    app.vpanes.sashpos(0, round(app.vpanes.winfo_height() * 0.5))
    app.vpanes.event_generate("<ButtonRelease-1>", x=5, y=5)
    settle(root, 0.3)


def batch_colour_tests(root, app, table):
    section("Batch Replace: cell colours")
    batch_input(root, app, NEUTRAL_2)
    batch_grid(root, app, [])
    check("an empty table is all white",
          shades(root, table, 0) == ["white"] * 2 and shades(root, table, 1) == ["white"] * 2)
    table.set_value(0, 0, "VFD_101")
    check("colouring is debounced, not done on each keystroke",
          shade(root, table.cell(0, 0)) == "white")
    settle(root)
    check("a row 0 string that is found is light green",
          shade(root, table.cell(0, 0)) == "green", shade(root, table.cell(0, 0)))
    check("an unused row under it stays white", shade(root, table.cell(1, 0)) == "white")
    table.set_value(0, 1, "Horn_9")
    settle(root)
    check("a string that is not found is yellow", shade(root, table.cell(0, 1)) == "yellow")
    hint = table.cell(0, 1).hint
    check("with a hint that says so", "not found" in hint.text.lower(), hint.text)
    table.cell(0, 1).event_generate("<Enter>")
    settle(root, 0.8)
    check("the hint pops up on hover", hint.window is not None)
    table.cell(0, 1).event_generate("<Leave>")
    root.update()
    check("and goes on leaving", hint.window is None)
    check("a found cell has no hint", table.cell(0, 0).hint.text == "")

    batch_grid(root, app, [["VFD_101", "Motor_1"], ["VFD_202", ""], ["", ""], ["", "Motor_3"]])
    settle(root)
    check("a blank cell in a used row is yellow",
          shades(root, table, 1)[:2] == ["white", "yellow"]
          and shades(root, table, 3)[:2] == ["yellow", "white"],
          (shades(root, table, 1), shades(root, table, 3)))
    check("an entirely blank row is never yellow",
          shades(root, table, 2) == ["white"] * table.n_cols
          and shades(root, table, table.n_rows - 1) == ["white"] * table.n_cols)
    check("a column with no row 0 string and nothing below is white",
          shade(root, table.cell(0, table.n_cols - 1)) == "white"
          and shade(root, table.cell(1, table.n_cols - 1)) == "white")

    check("a blank cell's yellow has a hint too",
          table.cell(1, 1).hint.text != "" and table.cell(3, 0).hint.text != "",
          (table.cell(1, 1).hint.text, table.cell(3, 0).hint.text))

    batch_grid(root, app, [["VFD_101", ""], ["VFD_202", "Motor_2"]])
    settle(root)
    check("row 0 blank above a filled cell is yellow, with a hint",
          shade(root, table.cell(0, 1)) == "yellow" and table.cell(0, 1).hint.text != "")
    check("and the cell below it is white", shade(root, table.cell(1, 1)) == "white")

    batch_grid(root, app, [["VFD_101", "vfd_101", "VFD_10"]])
    settle(root)
    check("a repeat of an earlier column and a string covered by one are yellow",
          shades(root, table, 0)[:3] == ["green", "yellow", "yellow"], shades(root, table, 0))
    reasons = [table.cell(0, k).hint.text for k in (1, 2)]
    check("each with its own reason", all(reasons) and reasons[0] != reasons[1], reasons)

    batch_grid(root, app, [["VFD_101", "Horn_9", "VFD_10"]])
    settle(root)
    missing, covered = (table.cell(0, k).hint.text for k in (1, 2))
    check("a covered string is not reported as simply not found",
          missing != covered and "so this column replaces nothing" in covered, covered)

    # Match options and the input text recolour.
    app.case_var.set(True)
    batch_grid(root, app, [["VFD_101", "vfd_101"]])
    settle(root)
    check("with Case sensitive, different case is not a repeat",
          "earlier" not in table.cell(0, 1).hint.text
          and "not found" in table.cell(0, 1).hint.text.lower(), table.cell(0, 1).hint.text)
    app.case_var.set(False)

    batch_grid(root, app, [["vfd_101", "Motor"]])
    settle(root)
    check("matching ignores case and finds inside names by default",
          shades(root, table, 0)[:2] == ["green", "green"], shades(root, table, 0))
    app.case_var.set(True)
    settle(root)
    check("ticking Case sensitive recolours", shades(root, table, 0)[:2] == ["yellow", "green"],
          shades(root, table, 0))
    app.case_var.set(False)
    app.word_var.set(True)
    settle(root)
    check("ticking Whole word recolours", shades(root, table, 0)[:2] == ["green", "yellow"],
          shades(root, table, 0))
    app.word_var.set(False)
    batch_input(root, app, "// Horn_9 note\nXIC(Tag_A);")
    batch_grid(root, app, [["Horn_9", "Tag_A"]])
    settle(root)
    check("a string only in a comment is not found",
          shades(root, table, 0)[:2] == ["yellow", "green"], shades(root, table, 0))
    app.comments_var.set(True)
    settle(root)
    check("ticking Include comments recolours", shade(root, table.cell(0, 0)) == "green")
    app.comments_var.set(False)
    settle(root)
    app.input_pane.text.delete("1.0", "end")
    app.input_pane.text.insert("1.0", "XIC(Horn_9);")
    app.input_pane.text.focus_force()
    root.update()
    app.input_pane.text.event_generate("<KeyRelease>")
    settle(root, 0.9)
    check("typing in the input recolours",
          shades(root, table, 0)[:2] == ["green", "yellow"], shades(root, table, 0))


def press(root, widget, sequence):
    """A key in a widget that has the focus; returns the widget focused after."""
    widget.focus_force()
    root.update()
    widget.event_generate(sequence)
    root.update()
    return root.focus_get()


def batch_grid_tests(root, app, table):
    section("Batch Replace: adding the trailing row and column")
    batch_input(root, app, NEUTRAL_2)
    batch_grid(root, app, [])
    last = table.cell(1, 1)
    last.focus_force()
    root.update()
    last.insert("end", "Tag_A")
    settle(root)
    check("nothing is added while still typing", size(table) == (2, 2), size(table))
    last.event_generate("<Button-1>", x=3, y=3)
    root.update()
    check("clicking in the cell being typed in adds nothing", size(table) == (2, 2))
    app.input_pane.text.focus_set()
    root.update()
    check("leaving a filled last cell adds a row and a column", size(table) == (3, 3),
          size(table))
    check("the new ones are blank and numbered on",
          table.value(2, 2) == "" and table.row_labels[2].cget("text") == "2"
          and table.rep_headings[2].cget("text") == "Rep3")
    for r, k in ((0, 0), (2, 2), (1, 1), (0, 0)):
        table.cell(r, k).focus_force()
        root.update()
    table.corner.event_generate("<Button-1>", x=3, y=3)
    app.input_pane.text.focus_set()
    root.update()
    check("clicking around never adds more", size(table) == (3, 3), size(table))

    for label, target in (("a row number", lambda: table.row_labels[0]),
                          ("a column heading", lambda: table.rep_headings[0]),
                          ("the status line", lambda: app.status),
                          ("a Copy button", lambda: table.text_cells[0][0].copy_button),
                          ("the grid's background", lambda: table.body)):
        batch_grid(root, app, [])
        cell = table.cell(1, 0)
        cell.focus_force()
        root.update()
        cell.insert("end", "Tag_A")
        root.update()
        target().event_generate("<Button-1>", x=2, y=2)
        root.update()
        check(f"a click on {label} leaves the cell", size(table) == (3, 2), size(table))

    section("Batch Replace: keyboard")
    batch_grid(root, app, [["a", ""], ["b", ""], ["c", ""]])
    rows = table.n_rows
    check("Tab moves right", press(root, table.cell(0, 0), "<Tab>") is table.cell(0, 1))
    check("Tab wraps to the next row",
          press(root, table.cell(0, table.n_cols - 1), "<Tab>") is table.cell(1, 0))
    check("Shift+Tab moves left",
          press(root, table.cell(1, 1), "<Shift-Tab>") is table.cell(1, 0))
    check("Shift+Tab wraps to the row above",
          press(root, table.cell(1, 0), "<Shift-Tab>") is table.cell(0, table.n_cols - 1))
    check("Enter goes down", press(root, table.cell(0, 1), "<Return>") is table.cell(1, 1))
    check("Down goes down", press(root, table.cell(1, 1), "<Down>") is table.cell(2, 1))
    check("Up goes up", press(root, table.cell(2, 1), "<Up>") is table.cell(1, 1))
    check("moving about adds nothing", table.n_rows == rows)

    batch_grid(root, app, [])
    cell = table.cell(0, 1)
    cell.insert("end", "x")
    after = press(root, cell, "<Tab>")
    check("Tab out of a filled last column lands in the new one",
          table.n_cols == 3 and after is table.cell(0, 2), (size(table), str(after)))
    batch_grid(root, app, [])
    cell = table.cell(1, 0)
    cell.insert("end", "x")
    after = press(root, cell, "<Return>")
    check("Enter out of a filled last row lands in the new one",
          table.n_rows == 3 and after is table.cell(2, 0), (size(table), str(after)))
    batch_grid(root, app, [])
    table.cell(1, 1).insert("end", "x")
    after = press(root, table.cell(1, 1), "<Tab>")
    check("Tab out of a filled last cell lands in the new row",
          size(table) == (3, 3) and after is table.cell(1, 2), (size(table), str(after)))

    section("Batch Replace: paste")

    def paste(r, k, text, select=False):
        seed_clip(root, text)
        cell = table.cell(r, k)
        cell.focus_force()
        root.update()
        if select:
            cell.selection_range(0, "end")
        cell.event_generate("<<Paste>>")
        root.update()

    batch_grid(root, app, [])
    paste(0, 0, "  VFD_101 \r\n")
    check("an Excel cell's trailing newline and spaces are stripped",
          table.value(0, 0) == "VFD_101" and table.value(1, 0) == "", repr(table.value(0, 0)))
    paste(0, 0, "VFD_102\n", select=True)
    check("pasting over a selection replaces it", table.value(0, 0) == "VFD_102",
          table.value(0, 0))
    batch_grid(root, app, [])
    paste(1, 1, "a\tb\t c \r\nd\te\tf\r\n")
    grid = table.grid_values()
    check("a multi-cell paste fills right and down from the cell",
          [row[1:4] for row in grid[1:3]] == [["a", "b", "c"], ["d", "e", "f"]]
          and grid[0] == [""] * table.n_cols and [row[0] for row in grid] == [""] * table.n_rows,
          grid)
    app.input_pane.text.focus_set()
    root.update()
    check("adding the rows and columns it needs, plus the blank ones",
          size(table) == (4, 5), size(table))
    batch_grid(root, app, [])
    paste(0, 0, "a\nb\nc")
    check("a one-column paste goes down", [row[0] for row in table.grid_values()][:3]
          == ["a", "b", "c"], table.grid_values())

    batch_grid(root, app, [])
    paste(0, 0, "\tVFD_101\r\n")
    check("two cells with the first empty still fill two cells",
          table.grid_values()[0][:2] == ["", "VFD_101"], table.grid_values()[0])
    batch_grid(root, app, [])
    paste(0, 0, "\r\nVFD_101\r\n")
    check("and a column with the first cell empty fills downwards",
          [row[0] for row in table.grid_values()][:2] == ["", "VFD_101"],
          [row[0] for row in table.grid_values()])
    batch_grid(root, app, [["keep_1", "keep_2"]])
    paste(0, 0, "VFD_101\t\r\n", select=True)
    check("two cells with the second empty blank the cell to the right",
          table.grid_values()[0][:2] == ["VFD_101", ""], table.grid_values()[0])


def menu_items(menu):
    return [(menu.entrycget(i, "label"), str(menu.entrycget(i, "state")))
            for i in range(menu.index("end") + 1)]


def batch_menu_tests(root, app, table):
    section("Batch Replace: right-click menus")
    batch_input(root, app, NEUTRAL_2)
    start = [["a", "b", "c"], ["d", "e", "f"], ["g", "h", "i"], ["j", "k", "l"]]
    batch_grid(root, app, start)
    posted = []
    table._popup = lambda menu, event: (posted.append(
        None if menu is None else menu_items(menu)), "break")[1]

    def right_click(widget):
        del posted[:]
        widget.event_generate("<Button-3>", x=2, y=2)
        root.update()
        return posted[0] if posted else None

    got = right_click(table.cell(2, 1))
    check("a Rep cell offers to delete its row and its column",
          got == [("Delete row 2", "normal"), ("Delete column Rep2", "normal")], got)
    got = right_click(table.cell(0, 0))
    check("row 0 cannot be deleted from a Rep cell",
          got == [("Delete row 0", "disabled"), ("Delete column Rep1", "normal")], got)
    for i, side in enumerate(("input", "output")):
        parts = table.text_cells[2][i]
        for name, widget in (("cell", parts.frame), ("Copy button", parts.copy_button),
                             ("icon", parts.icon)):
            got = right_click(widget)
            check(f"right-click on the {side} {name} offers Delete row 2",
                  got == [("Delete row 2", "normal")], got)
        got = right_click(table.text_cells[0][i].frame)
        check(f"nothing for row 0's {side} cell", got is None, got)
    table._popup = type(table)._popup.__get__(table)

    table.cell_menu(1, 0).invoke(0)
    root.update()
    grid = table.grid_values()
    check("Delete row removes that row and the later ones move up",
          [row[0] for row in grid] == ["a", "g", "j", ""], grid)
    check("rows are renumbered",
          [w.cget("text") for w in table.row_labels] == ["0", "1", "2", "3"])
    check("the status line says which row", "row 1" in status_of(app).lower(), status_of(app))
    table.cell_menu(0, 1).invoke(1)
    root.update()
    grid = table.grid_values()
    check("Delete column removes that column and the later ones move left",
          grid[0] == ["a", "c", ""] and grid[1] == ["g", "i", ""], grid)
    check("columns are renumbered",
          [w.cget("text") for w in table.rep_headings] == ["Rep1", "Rep2", "Rep3"])
    check("the status line says which column", "Rep2" in status_of(app), status_of(app))
    table.row_menu(2).invoke(0)
    root.update()
    check("the text cell's menu deletes its row",
          [row[0] for row in table.grid_values()] == ["a", "g", ""], table.grid_values())

    batch_grid(root, app, [["a"], ["b"]])
    table.cell_menu(1, 0).invoke(0)
    root.update()
    check("deleting down to the minimum keeps two rows",
          size(table) == (2, 2) and table.value(1, 0) == "", table.grid_values())
    table.cell_menu(1, 0).invoke(1)
    table.cell_menu(1, 0).invoke(1)
    root.update()
    check("deleting columns keeps two Rep columns",
          size(table) == (2, 2) and table.grid_values() == [["", ""], ["", ""]],
          table.grid_values())
    batch_grid(root, app, [["a"], ["b", "c"]])
    table.cell_menu(2, 0).invoke(0)          # the blank row itself
    root.update()
    check("the trailing blank row and column come back after a delete",
          not table.row_in_use(table.n_rows - 1)
          and all(row[-1] == "" for row in table.grid_values())
          and size(table) == (3, 3), table.grid_values())


def batch_copy_tests(root, app, table):
    section("Batch Replace: copying one routine")
    source = "// VFD_101 drive\n" + NEUTRAL_2.replace(";XIC", ";\nXIC")
    app.set_input_text(source)
    app.do_convert(reformat=True)
    root.update()
    batch_grid(root, app, [["VFD_101", "Motor_1"], ["VFD_202", "Motor_2"]])
    settle(root)
    row1_n = "XIC(VFD_202.Run)OTE(Motor_2);XIC(Motor_2)OTE(Lamp_1);"
    row1_a = "XIC VFD_202.Run OTE Motor_2 EOR SOR XIC Motor_2 OTE Lamp_1 EOR"

    def copy(r, i):
        seed_clip(root)
        table.text_cells[r][i].copy_button.invoke()
        root.update()
        return clip(root)

    for r, i, want in ((0, 0, NEUTRAL_2), (0, 1, ASCII_2), (1, 0, row1_n), (1, 1, row1_a)):
        got = copy(r, i)
        check(f"row {r} {'input' if i == 0 else 'output'} copies one line", got == want, got)
    check("the status names the row and format",
          "row 1" in status_of(app).lower() and "ASCII" in status_of(app), status_of(app))
    check("nothing to warn about, nothing added",
          "blank" not in status_of(app) and "not found" not in status_of(app), status_of(app))

    # Live cells and input, with no wait for any debounce.
    table.set_value(1, 0, "VFD_303")
    check("Copy reads the live cell", copy(1, 0) == row1_n.replace("VFD_202", "VFD_303"),
          clip(root))
    app.input_pane.text.insert("end", "\nXIC(VFD_101);")
    got = copy(1, 0)
    check("and the live input", got.endswith("XIC(VFD_303);"), got)

    batch_input(root, app, NEUTRAL_2)
    batch_grid(root, app, [["Motor_1", "Lamp_1"], ["Lamp_1", "Motor_1"]])
    got = copy(1, 0)
    check("two names swap, in one pass",
          got == "XIC(VFD_101.Run)OTE(Lamp_1);XIC(Lamp_1)OTE(Motor_1);", got)
    batch_grid(root, app, [["Motor", "Motor_1"], ["Pump", "Fan_2"]])
    got = copy(1, 0)
    check("the longest find wins", got == "XIC(VFD_101.Run)OTE(Fan_2);XIC(Fan_2)OTE(Lamp_1);", got)
    batch_grid(root, app, [["  Lamp_1 ", "", "VFD_101"], [" Horn_1 ", "Zed", "  "]])
    got = copy(1, 0)
    check("edges are stripped, a blank find is ignored, a blank value keeps the original",
          got == NEUTRAL_2.replace("Lamp_1", "Horn_1"), got)
    status = status_of(app)
    check("the status says which Rep was left at the original",
          "Rep3 blank" in status, status)
    batch_grid(root, app, [["VFD_101", "Horn_9"], ["VFD_202", "x"]])
    got = copy(1, 0)
    check("a string that is not found still copies, and the status says so",
          got == NEUTRAL_2.replace("VFD_101", "VFD_202")
          and "Rep2" in status_of(app) and "not found" in status_of(app), status_of(app))
    batch_grid(root, app, [["VFD_101"], [r"A\1B"]])
    got = copy(1, 0)
    check("a replacement is taken literally", got == NEUTRAL_2.replace("VFD_101", r"A\1B"), got)
    batch_grid(root, app, [["motor_1"], ["Pump_1"]])
    app.case_var.set(True)
    check("Case sensitive governs the copy", copy(1, 0) == NEUTRAL_2, clip(root))
    app.case_var.set(False)
    batch_grid(root, app, [["Motor"], ["Pump"]])
    app.word_var.set(True)
    check("Whole word governs the copy", copy(1, 0) == NEUTRAL_2, clip(root))
    app.word_var.set(False)

    batch_input(root, app, "// Tag_A\nXIC(Tag_A)OTE(Tag_B);")
    batch_grid(root, app, [["Tag_A"], ["Tag_C"]])
    table.show_preview(1, "input")
    root.update()
    check("comments are left alone by default",
          table.preview_pane.get() == "// Tag_A\nXIC(Tag_C)OTE(Tag_B);",
          repr(table.preview_pane.get()))
    app.comments_var.set(True)
    table.close_preview()
    table.show_preview(1, "input")
    root.update()
    check("Include comments replaces in them too",
          table.preview_pane.get() == "// Tag_C\nXIC(Tag_C)OTE(Tag_B);",
          repr(table.preview_pane.get()))
    check("a copy never carries the comments", copy(1, 0) == "XIC(Tag_C)OTE(Tag_B);", clip(root))
    app.comments_var.set(False)
    table.close_preview()

    section("Batch Replace: refusals")
    one = "XIC(Tag_A)OTE(Tag_B);"
    batch_input(root, app, one)
    deep = "Tag_B)" + "[" * (converter.MAX_BRANCH_DEPTH + 5)
    for label, find, value, word in (
            ("a different rung count", "Tag_B", "Tag_B);XIC(Tag_C", "rung"),
            ("a different format", one, "XIC Tag_A OTE Tag_B EOR", "ASCII"),
            ("a conversion failure", "Tag_B);", deep + ");", "convert")):
        batch_grid(root, app, [[find], [value]])
        settle(root)
        for i in range(2):
            got = copy(1, i)
            check(f"{label}: {'input' if i == 0 else 'output'} Copy copies nothing",
                  got == "untouched", got[:60])
        check(f"{label}: the status says why",
              "row 1" in status_of(app).lower() and word in status_of(app), status_of(app)[:120])
        table.show_preview(1, "output")
        root.update()
        check(f"{label}: the preview says why instead of showing rungs",
              table.preview.winfo_ismapped() == 1
              and table.preview_message.winfo_ismapped() == 1
              and not table.preview_pane.winfo_ismapped()
              and word in table.preview_message.cget("text"),
              table.preview_message.cget("text")[:120])
        table.close_preview()
    batch_grid(root, app, [["Tag_B"], ["Tag_D"]])
    table.show_preview(1, "output")
    root.update()
    check("after a refusal the preview shows rungs again",
          table.preview_pane.winfo_ismapped() == 1
          and not table.preview_message.winfo_ismapped())
    table.close_preview()

    batch_input(root, app, "XIC Tag_A OTE Tag_B EOR")
    batch_grid(root, app, [["Tag_B"], ["Tag_B Tag_C"]])
    warnings = converter.convert("XIC Tag_A OTE Tag_B Tag_C EOR").warnings
    copy(1, 0)
    check("a warning the original didn't have is in the status",
          warnings and warnings[0] in status_of(app), status_of(app))
    batch_input(root, app, "XIC Tag_A OTE Tag_B Tag_X EOR")
    batch_grid(root, app, [["Tag_A"], ["Tag_D"]])
    copy(1, 0)
    check("a warning the original already had is not repeated",
          app.current_warnings and app.current_warnings[0] not in status_of(app),
          status_of(app))

    section("Batch Replace: when Copy is disabled")

    def states():
        return [[(disabled(c.copy_button), c.enabled) for c in row] for row in table.text_cells]

    off, on = (True, False), (False, True)
    batch_input(root, app, one)
    batch_grid(root, app, [["Tag_A"], ["Tag_C"], [], ["Tag_D"]])
    settle(root)
    check("enabled for row 0 and used rows, disabled for blank rows",
          states() == [[on] * 2, [on] * 2, [off] * 2, [on] * 2, [off] * 2], states())
    check("the Copy All buttons are enabled",
          not disabled(table.copy_input_all_button)
          and not disabled(table.copy_output_all_button))
    table.set_value(2, 1, "x")
    settle(root)
    check("a row enables once it has text anywhere", states()[2] == [on] * 2)
    table.set_value(2, 1, "   ")
    settle(root)
    check("spaces alone leave a row unused", states()[2] == [off] * 2)
    batch_input(root, app, "")
    settle(root)
    check("with no valid conversion every Copy is disabled",
          all(s == off for row in states() for s in row), states())
    check("and both Copy All buttons",
          disabled(table.copy_input_all_button) and disabled(table.copy_output_all_button))
    icon = table.text_cells[0][0].icon
    icon.event_generate("<Enter>")
    settle(root)
    check("and no preview opens",
          table.preview is None or not table.preview.winfo_ismapped())
    icon.event_generate("<Leave>")
    seed_clip(root)
    table.copy_row(1, "input")
    table.copy_all("input")
    check("nothing reaches the clipboard", clip(root) == "untouched", clip(root))


def batch_copy_all_tests(root, app, table):
    section("Batch Replace: Copy Input All and Copy Output All")
    grid = [["VFD_101", "Motor_1"], ["VFD_202", "Motor_2"], [], ["VFD_303", "Motor_3"]]
    want_n = "".join(NEUTRAL_2.replace("VFD_101", v).replace("Motor_1", m)
                     for v, m in (("VFD_101", "Motor_1"), ("VFD_202", "Motor_2"),
                                  ("VFD_303", "Motor_3")))
    want_a = converter.convert(want_n).output          # as convert() joins ASCII rungs

    def copy_all(button):
        seed_clip(root)
        button.invoke()
        root.update()
        return clip(root)

    for fmt, source, in_want, out_want, out_kind in (
            ("Neutral", NEUTRAL_2, want_n, want_a, "ASCII"),
            ("ASCII", ASCII_2, want_a, want_n, "Neutral")):
        batch_input(root, app, source)
        batch_grid(root, app, grid)
        settle(root)
        for side, button, want, kind in (
                ("Input", table.copy_input_all_button, in_want, fmt),
                ("Output", table.copy_output_all_button, out_want, out_kind)):
            got = copy_all(button)
            check(f"{fmt} input: Copy {side} All joins every used row, row 0 first",
                  got == want, got)
            check(f"{fmt} input: Copy {side} All is one clean line",
                  "\n" not in got and got == got.strip()
                  and converter.convert(got).kind == kind
                  and converter.convert(got).rung_count == 6, got)
            status = status_of(app)
            check(f"{fmt} input: Copy {side} All status gives routines, rungs and format",
                  "3 routine" in status and "6 rung" in status and kind in status, status)

    batch_input(root, app, NEUTRAL_2)
    batch_grid(root, app, [["VFD_101", "Motor_1", "Horn_9"], ["VFD_2", "Motor_2", "x"],
                           ["VFD_3", "", "x"], [], ["VFD_5", "", "x"]])
    copy_all(table.copy_input_all_button)
    status = status_of(app)
    check("cautions are summarised by row", "Rep2 blank in rows 2, 4" in status, status)
    check("and a row 0 string that was not found is named",
          "Rep3" in status and "not found" in status, status)

    batch_grid(root, app, [["Motor_1"], ["Motor_2"], ["M);XIC(N"], ["Motor_4"], ["P);XIC(Q"]])
    for side, button in (("Input", table.copy_input_all_button),
                         ("Output", table.copy_output_all_button)):
        got = copy_all(button)
        status = status_of(app)
        check(f"one bad row: Copy {side} All copies nothing", got == "untouched", got[:60])
        check(f"Copy {side} All names each bad row and the reason",
              "rows 2, 4: " in status and "rung" in status, status)

    batch_grid(root, app, [["Motor_1"]] + [["M);XIC(N"]] * 30)
    copy_all(table.copy_input_all_button)
    status = status_of(app)
    check("many rows failing alike give the reason once, with every row",
          status.count("rung(s)") == 1 and "rows 1, 2, 3, " in status
          and ", 30: " in status, status)


    batch_grid(root, app, [["Motor_1"], ["Motor_2"]])
    cell = table.cell(2, 0)
    cell.focus_force()
    root.update()
    cell.insert("end", "Motor_3")
    seed_clip(root)
    table.copy_input_all_button.invoke()
    root.update()
    check("Copy All includes text still being typed, and commits it",
          "Motor_3" in clip(root) and table.n_rows == 4, (table.n_rows, clip(root)))
    batch_grid(root, app, [["Motor_1"], ["Motor_2"]])
    table.cell(2, 0).focus_force()
    table.cell(2, 0).insert("end", "Motor_3")
    root.update()
    table.text_cells[0][0].copy_button.invoke()
    root.update()
    check("a single Copy commits the cell being typed in too", table.n_rows == 4, table.n_rows)

    batch_grid(root, app, [])
    got = copy_all(table.copy_output_all_button)
    check("with only the original, Copy All gives just that", got == ASCII_2, got)

    # A routine that still ends in an empty rung once the END rung is dropped.
    for fmt, source, row0, row1 in (
            ("Neutral", "XIC(a)OTE(b);;;", "XIC(a)OTE(b);;", "XIC(c)OTE(b);;"),
            ("ASCII", "XIC a OTE b EOR SOR EOR SOR EOR",
             "XIC a OTE b EOR SOR EOR", "XIC c OTE b EOR SOR EOR")):
        app.set_input_text(source)
        app.do_convert(reformat=False)          # as typed; a reformat drops one more
        root.update()
        batch_grid(root, app, [["a"], ["c"]])
        got = copy_all(table.copy_input_all_button)
        want = row0 + row1 if fmt == "Neutral" else f"{row0} SOR {row1}"
        check(f"{fmt}: Copy All keeps routines that end in an empty rung",
              got == want, (got, status_of(app)))
        got = copy_all(table.copy_output_all_button)
        check(f"{fmt}: and so does the other column",
              got != "untouched" and "4 rung" in status_of(app), (got, status_of(app)))


def toplevels(widget):
    out = []
    for child in widget.winfo_children():
        if child.winfo_class() == "Toplevel":
            out.append(child)
        out += toplevels(child)
    return out


def batch_preview_tests(root, app, table):
    section("Batch Replace: the preview popup")
    source = "// START DRIVE\n" + NEUTRAL_2.replace(";XIC", ";\nXIC")
    batch_input(root, app, source)
    batch_grid(root, app, [["VFD_101"], ["VFD_202"]])
    settle(root)
    icon_in, icon_out = table.text_cells[1][0].icon, table.text_cells[1][1].icon

    def is_open():
        return table.preview is not None and table.preview.winfo_ismapped() == 1

    app.input_pane.text.focus_force()
    root.update()
    focused = root.focus_get()
    icon_in.event_generate("<Enter>")
    settle(root)
    check("hovering the icon opens the popup", is_open())
    pane = table.preview_pane
    check("one rung per line, with comments",
          pane.get() == "// START DRIVE\nXIC(VFD_202.Run)OTE(Motor_1);\nXIC(Motor_1)OTE(Lamp_1);",
          repr(pane.get()))
    settle(root, 0.2)
    nums = [pane.gutter.itemcget(i, "text") for i in pane.gutter.find_all()]
    check("with a rung-number gutter", nums == ["0", "1"], nums)
    check("and syntax colours",
          tags_at(pane, "XIC") == [converter.TAG_INSTRUCTION]
          and tags_at(pane, "START") == [converter.TAG_COMMENT],
          (tags_at(pane, "XIC"), tags_at(pane, "START")))
    check("it never takes focus", root.focus_get() is focused, str(root.focus_get()))
    pane.text.event_generate("<Button-1>", x=20, y=20)
    root.update()
    check("even when clicked", root.focus_get() is focused, str(root.focus_get()))
    check("it has no window frame", bool(table.preview.wm_overrideredirect()))
    short = (table.preview.winfo_width(), table.preview.winfo_height())
    screen = (root.winfo_screenwidth(), root.winfo_screenheight())
    check("sized to a short routine", short[1] < screen[1] * 0.3 and short[0] < screen[0] * 0.5,
          short)

    icon_in.event_generate("<Leave>")
    table.preview.event_generate("<Enter>")
    settle(root, 0.8)
    check("it stays while the pointer is on the popup", is_open())
    table.preview.event_generate("<Leave>")
    icon_in.event_generate("<Enter>")
    settle(root, 0.8)
    check("and back on the icon", is_open())
    icon_in.event_generate("<Leave>")
    root.update()
    check("it does not vanish the instant the pointer leaves", is_open())
    settle(root, 0.8)
    check("it closes shortly after leaving both", not is_open())

    icon_in.event_generate("<Enter>")
    settle(root)
    icon_in.event_generate("<Leave>")
    icon_out.event_generate("<Enter>")
    settle(root)
    check("only one popup at a time", len(toplevels(table)) == 1 and is_open(),
          len(toplevels(table)))
    check("and it shows the icon hovered",
          table.preview_pane.get().split("\n")[1] == "XIC VFD_202.Run OTE Motor_1 EOR",
          repr(table.preview_pane.get()))
    icon_out.event_generate("<Leave>")
    settle(root, 0.8)

    table.text_cells[0][0].icon.event_generate("<Enter>")
    settle(root)
    check("row 0 previews the original",
          "VFD_101" in table.preview_pane.get() and "VFD_202" not in table.preview_pane.get())
    table.close_preview()

    table.set_value(1, 0, "VFD_404")
    icon_in.event_generate("<Enter>")
    settle(root, 0.3)
    check("the preview reads the live cells", "VFD_404" in table.preview_pane.get(),
          repr(table.preview_pane.get()))
    app.input_pane.text.insert("end", "\nXIC(VFD_101);")
    icon_in.event_generate("<Leave>")
    table.close_preview()
    table.show_preview(1, "input")
    root.update()
    check("and the live input", "XIC(VFD_404);" in table.preview_pane.get(),
          repr(table.preview_pane.get()))

    check("the popup belongs to the table, so it closes with the window",
          str(table.preview).startswith(str(table)))
    check("open before hiding the table", is_open())
    app.toggle_batch(False)
    root.update()
    check("hiding the table closes it", not is_open())
    app.toggle_batch(True)
    settle(root, 0.3)
    batch_grid(root, app, [["VFD_101"], ["VFD_202"], ["VFD_303"]])
    settle(root)
    table.show_preview(1, "input")
    root.update()
    table.delete_row(1)
    root.update()
    check("deleting the row closes it", not is_open())

    # The rows below move up, so an identical one now sits where it was.
    batch_grid(root, app, [["VFD_101"], ["VFD_202"], ["VFD_202"]])
    settle(root)
    table.show_preview(1, "input")
    root.update()
    table.delete_row(1)
    root.update()
    check("even when the row that moves up reads the same", not is_open())

    long_tag = "Tag_" + "x" * 600
    batch_input(root, app, "".join(f"XIC(In_{n})OTE({long_tag if n == 3 else 'Out'});"
                                   for n in range(150)))
    batch_grid(root, app, [])
    settle(root)
    icon = table.text_cells[0][0].icon
    icon.event_generate("<Enter>")
    settle(root)
    win = table.preview
    x, y, w, h = (win.winfo_rootx(), win.winfo_rooty(), win.winfo_width(), win.winfo_height())
    check("a big routine's popup is capped to the screen", w < screen[0] and h < screen[1],
          (w, h, screen))
    check("and kept on screen", 0 <= x and x + w <= screen[0] and 0 <= y and y + h <= screen[1],
          (x, y, w, h))
    check("it is taller for more rungs", h > short[1], (h, short[1]))
    text = table.preview_pane.text
    top = text.yview()[0]
    icon.event_generate("<MouseWheel>", delta=-120)
    root.update()
    down = text.yview()[0]
    check("the wheel over the icon scrolls it", down > top, (top, down))
    icon.event_generate("<MouseWheel>", delta=120)
    root.update()
    check("both ways", text.yview()[0] < down, (down, text.yview()[0]))
    text.yview_moveto(0)
    text.event_generate("<MouseWheel>", delta=-120, x=20, y=20)
    root.update()
    check("so does the wheel over the popup", text.yview()[0] > 0, text.yview()[0])
    icon.event_generate("<Leave>")
    table.close_preview()

    # The window pushed towards the bottom right corner of the screen.
    geometry = root.geometry()
    root.geometry(f"+{screen[0] - 260}+{screen[1] - icon.winfo_rooty() + root.winfo_rooty() - 90}")
    settle(root, 0.3)
    at = (icon.winfo_rootx(), icon.winfo_rooty())
    table.show_preview(0, "input")
    root.update()
    x, y, w, h = (win.winfo_rootx(), win.winfo_rooty(), win.winfo_width(), win.winfo_height())
    check("near the screen's corner the popup still opens fully on screen",
          0 <= x and x + w <= screen[0] and 0 <= y and y + h <= screen[1],
          (x, y, w, h, "icon", at))
    check("without covering the icon", x + w <= at[0] or x >= at[0] + icon.winfo_width(),
          (x, w, at))
    table.close_preview()
    root.geometry(geometry)
    settle(root, 0.3)
    icon.event_generate("<Leave>")
    table.close_preview()

    batch_preview_size_tests(root, app, table)
    batch_preview_drag_tests(root, app, table)


def batch_preview_size_tests(root, app, table):
    """The popup must fit its text the first time it is built, not the second."""
    linespace = tkfont.Font(font=("Consolas", 10)).metrics("linespace")

    def first_popup(source, label, lines=None):
        batch_input(root, app, source)
        batch_grid(root, app, [])
        settle(root)
        table.close_preview()
        if table.preview is not None:
            table.preview.destroy()             # as at the start of a session
            table.preview = None
        table._build_preview()
        text = table.preview_pane.text
        real_count, counted = text.count, []
        text.count = lambda *a: counted.append(a) or real_count(*a)
        table.show_preview(0, "input")
        text.count = real_count
        root.update()
        check(f"{label}: sized without counting the widget's pixels", not counted, counted)
        height = table.preview.winfo_height()
        if lines is not None:
            check(f"{label}: the first popup is as tall as its {lines} line(s)",
                  height == lines * linespace + 10, (height, linespace))
        else:
            pixels = real_count("1.0", "end", "update", "ypixels")
            pixels = pixels[0] if isinstance(pixels, tuple) else pixels
            check(f"{label}: the popup fits its wrapped text",
                  pixels + 10 <= height <= pixels + 10 + 2 * linespace,
                  (height, pixels))
            check(f"{label}: and the text does wrap",
                  pixels > 2 * linespace, pixels)
        table.close_preview()

    first_popup("XIC(a)OTE(b);XIC(c)OTE(d);XIC(e)OTE(f);", "short routine", lines=3)
    first_popup("XIC(%s)OTE(b);" % ("x" * 100), "wider routine", lines=1)
    rung = "".join(f"XIC(Drive_{n}.Ready)XIO(Motor_{n}.Fault)" for n in range(40))
    first_popup(rung + "OTE(Lamp_1);", "long Neutral rung")
    first_popup(converter.convert(rung + "OTE(Lamp_1);").output, "long ASCII rung")


def batch_preview_drag_tests(root, app, table):
    """The button held while the pointer leaves the icon: the release decides."""
    batch_input(root, app, "XIC(a)OTE(b);")
    batch_grid(root, app, [])
    settle(root)
    icon = table.text_cells[0][0].icon

    def is_open():
        return table.preview is not None and table.preview.winfo_ismapped() == 1

    def drag_to(widget):
        table.close_preview()
        table.show_preview(0, "input")
        root.update()
        icon.event_generate("<ButtonPress-1>", x=5, y=5)
        icon.event_generate("<Leave>", state=0x100)
        x = widget.winfo_rootx() + 5 if widget is not None else -5000
        y = widget.winfo_rooty() + 5 if widget is not None else -5000
        icon.event_generate("<ButtonRelease-1>", rootx=x, rooty=y)
        settle(root, 0.8)
        return is_open()

    check("dragging off the icon and releasing closes the popup", not drag_to(None))
    check("releasing back on the icon keeps it", drag_to(icon))
    table.show_preview(0, "input")
    root.update()
    check("releasing over the popup keeps it", drag_to(table.preview_pane.text))
    table.close_preview()


def batch_scroll_tests(root, app, table):
    section("Batch Replace: scrolling")
    batch_input(root, app, NEUTRAL_2)
    batch_grid(root, app, [[f"t{r}_{k}" for k in range(12)] for r in range(40)])
    settle(root, 0.3)
    body = table.body

    def box(w):
        return w.winfo_rootx(), w.winfo_rooty()

    def aligned():
        bad = []
        # Tk only places the widgets that are in view, so only those are compared.
        for r in range(table.n_rows):
            parts = [table.row_labels[r], table.cell(r, 0), table.text_cells[r][0].frame,
                     table.text_cells[r][1].frame]
            parts = [w for w in parts if w.winfo_ismapped()]
            if len({(w.winfo_rooty(), w.winfo_height()) for w in parts}) > 1:
                bad.append((r, [(w.winfo_rooty(), w.winfo_height()) for w in parts]))
        for k in range(table.n_cols):
            head, cell = table.rep_headings[k], table.cell(0, k)
            if (head.winfo_ismapped() and cell.winfo_ismapped()
                    and head.winfo_rootx() != cell.winfo_rootx()):
                bad.append(("column", k))
        return bad

    check("rows and columns line up", not aligned(), aligned())
    check("all rows are one height",
          len({table.cell(r, 0).winfo_height() for r in range(table.n_rows)
               if table.cell(r, 0).winfo_ismapped()}) == 1)
    heading, side = box(table.rep_headings[0]), box(table.side_headings[0])
    number, textcell, cell = (box(table.row_labels[0]), box(table.text_cells[0][0].frame),
                              box(table.cell(0, 0)))
    body.event_generate("<MouseWheel>", delta=-120)
    root.update()
    check("the wheel scrolls the rows down", box(table.cell(0, 0))[1] < cell[1])
    check("headings stay put",
          box(table.rep_headings[0]) == heading and box(table.side_headings[0]) == side)
    check("rows still line up", not aligned(), aligned())
    table.cell(1, 0).event_generate("<MouseWheel>", delta=120)
    root.update()
    check("the wheel over a cell scrolls back", box(table.cell(0, 0))[1] == cell[1],
          (box(table.cell(0, 0)), cell))
    table.row_labels[0].event_generate("<MouseWheel>", delta=-120)
    root.update()
    check("the wheel over a row number scrolls too", box(table.cell(0, 0))[1] < cell[1])
    table.row_labels[0].event_generate("<MouseWheel>", delta=120)
    root.update()

    body.event_generate("<Shift-MouseWheel>", delta=-120)
    root.update()
    check("Shift+wheel scrolls sideways", box(table.cell(0, 0))[0] < cell[0])
    check("row numbers and text columns stay put",
          box(table.row_labels[0]) == number and box(table.text_cells[0][0].frame) == textcell
          and box(table.side_headings[0]) == side)
    check("Rep headings move with their columns", not aligned(), aligned())
    table.cell(1, 1).event_generate("<Shift-MouseWheel>", delta=120)
    root.update()

    def visible(w):
        root.update()
        return (w.winfo_rootx() >= body.winfo_rootx() - 1
                and w.winfo_rootx() + w.winfo_width()
                <= body.winfo_rootx() + body.winfo_width() + 1
                and w.winfo_rooty() >= body.winfo_rooty() - 1
                and w.winfo_rooty() + w.winfo_height()
                <= body.winfo_rooty() + body.winfo_height() + 1)

    far = table.cell(30, 10)
    check("a far cell starts out of view", not visible(far))
    here = table.cell(0, 0)
    for _ in range(30):
        here = press(root, here, "<Down>")
    check("moving down past the bottom scrolls the cell into view",
          here is table.cell(30, 0) and visible(here), str(here))
    for _ in range(10):
        here = press(root, here, "<Tab>")
    check("moving right past the edge does too", here is far and visible(here), str(here))
    check("with rows and headings following", not aligned(), aligned())
    for _ in range(30):
        here = press(root, here, "<Up>")
    for _ in range(10):
        here = press(root, here, "<Shift-Tab>")
    check("and back again", here is table.cell(0, 0) and visible(here) and not aligned(),
          (str(here), aligned()))

    # A cell clicked while only partly in view.
    app.input_pane.text.focus_force()
    root.update()
    part = table.cell(10, 1)
    row_h = table.cell(0, 0).winfo_height()
    total = table.n_rows * (table.row_labels[1].winfo_rooty()
                            - table.row_labels[0].winfo_rooty())
    step = table.row_labels[1].winfo_rooty() - table.row_labels[0].winfo_rooty()
    table._yview("moveto", (10 * step + row_h // 2) / total)
    root.update()
    check("a cell starts half hidden", part.winfo_ismapped() and not visible(part))
    part.focus_force()
    check("focusing it brings all of it into view", visible(part))
    check("still lined up", not aligned(), aligned())


def make_data_object(formats: dict[int, bytes]):
    """An in-process OLE data object (the shell's own) holding HGLOBAL formats."""
    import ctypes
    from ctypes import wintypes as wt
    shell32, k32 = ctypes.WinDLL("shell32"), ctypes.WinDLL("kernel32")
    shell32.SHCreateDataObject.argtypes = [ctypes.c_void_p, wt.UINT, ctypes.c_void_p,
                                           ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.POINTER(ctypes.c_void_p)]
    k32.GlobalAlloc.restype = k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    k32.GlobalLock.argtypes = k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    iid = ctypes.create_string_buffer(bytes.fromhex("0E01000000000000C000000000000046"), 16)
    obj = ctypes.c_void_p()
    shell32.SHCreateDataObject(None, 0, None, None, iid, ctypes.byref(obj))

    class FORMATETC(ctypes.Structure):
        _fields_ = [("cfFormat", wt.WORD), ("ptd", ctypes.c_void_p), ("dwAspect", wt.DWORD),
                    ("lindex", wt.LONG), ("tymed", wt.DWORD)]

    class STGMEDIUM(ctypes.Structure):
        _fields_ = [("tymed", wt.DWORD), ("handle", ctypes.c_void_p),
                    ("pUnkForRelease", ctypes.c_void_p)]

    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    set_data = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(FORMATETC),
                                  ctypes.POINTER(STGMEDIUM), wt.BOOL)(vtbl[7])
    for cf, payload in formats.items():
        h = k32.GlobalAlloc(2, len(payload))
        ctypes.memmove(k32.GlobalLock(h), payload, len(payload))
        k32.GlobalUnlock(h)
        set_data(obj, ctypes.byref(FORMATETC(cf, None, 1, -1, 1)),
                 ctypes.byref(STGMEDIUM(1, h, None)), True)
    return obj


def drag_and_drop_tests(root, app, tmp):
    import ctypes
    from ctypes import wintypes as wt

    section("Drag and drop")
    target = app.drop_target
    check("window is registered as a drop target", target is not None and target.hwnd)
    if target is None:
        return
    ole32 = ctypes.WinDLL("ole32")
    ole32.RegisterDragDrop.argtypes = [wt.HWND, ctypes.c_void_p]
    hr = ole32.RegisterDragDrop(target.hwnd, target.pointer) & 0xFFFFFFFF
    check("OLE already holds the registration", hr == 0x80040101, hex(hr))   # ALREADYREGISTERED

    def call(index, *args):
        vtbl = ctypes.cast(target.pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        types = {3: [ctypes.c_void_p, wt.DWORD, ctypes.c_uint64, ctypes.POINTER(wt.DWORD)],
                 6: [ctypes.c_void_p, wt.DWORD, ctypes.c_uint64, ctypes.POINTER(wt.DWORD)]}
        fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types[index])(vtbl[index])
        return fn(target.pointer, *args)

    def drag(obj, allowed, drop=False):
        effect = wt.DWORD(allowed)
        call(3, obj, 1, 0, ctypes.byref(effect))
        if drop:
            effect = wt.DWORD(allowed)
            call(6, obj, 0, 0, ctypes.byref(effect))
        return effect.value

    # Shaped like Studio's drag: an ANSI file list naming a scrap in a temp
    # folder, plus the rung as plain text.
    scrap = os.path.join(tmp, "RSLogix 5000 RLL Scrap 'XIC(Conveyor...'.shs")
    with open(scrap, "wb") as fh:
        fh.write(converter.SHS_ONE_RUNG)
    hdrop = ((20).to_bytes(4, "little") + bytes(16) + scrap.encode("mbcs") + b"\0\0")
    rung_text = "XIC(Conveyor[2].Ready)OTE(Conveyor[2].Run);".encode("utf-16-le") + b"\0\0"
    studio_like = make_data_object({converter.CF_HDROP: hdrop,
                                    converter.CF_UNICODETEXT: rung_text})
    check("offers copy when the source allows copy or move",
          drag(studio_like, 1 | 2 | 0x80000000) == 1)
    check("refuses a move-only drag, so the source never deletes rungs",
          drag(studio_like, 2) == 0)
    check("refuses data with neither a file nor text",
          drag(make_data_object({16: bytes(4)}), 1) == 0)                    # CF_LOCALE

    app.set_input_text("XIC(old)OTE(old);")
    effect = drag(studio_like, 1 | 2, drop=True)
    check("drop reports a copy", effect == 1, effect)
    os.remove(scrap)                      # Studio may delete its scrap after the drop
    check("drop waits for the event loop", app.input_pane.get() == "XIC(old)OTE(old);")
    settle(root)
    lines = app.input_pane.get().split("\n")
    check("a dropped Studio scrap loads its rung and comment",
          lines == ["// START CONVEYOR 2", "XIC(Conveyor[2].Ready)OTE(Conveyor[2].Run);"],
          lines)
    check("status names the dropped file",
          "1 rung(s) and 1 comment(s)" in app.status.cget("text")
          and "dropped file RSLogix 5000 RLL Scrap" in app.status.cget("text"),
          app.status.cget("text")[:70])

    text_only = make_data_object({converter.CF_UNICODETEXT: "XIC(t1)OTE(t2);\0".encode("utf-16-le")})
    drag(text_only, 1, drop=True)
    settle(root)
    check("dropped text replaces the input", app.input_pane.get() == "XIC(t1)OTE(t2);",
          app.input_pane.get()[:40])
    check("status says dropped text has no comments",
          "had no comments" in app.status.cget("text"))

    txt = os.path.join(tmp, "rungs.txt")
    with open(txt, "w", encoding="utf-8") as fh:
        fh.write("XIC(f1)OTE(f2);")
    app.handle_drop([txt, scrap], b"XIC(f1)OTE(f2);", None)
    check("several files: the first loads and the status says so",
          app.input_pane.get() == "XIC(f1)OTE(f2);"
          and "first of 2 dropped files" in app.status.cget("text"),
          app.status.cget("text")[-40:])

    # A real drag from another program reaches the drop target from *inside*
    # Tk's event loop. Calling Tk there aborted the process ("Fatal Python
    # error: PyEval_RestoreThread"), which the direct calls above cannot show.
    # A native Windows timer delivers the drop the same way. If this regresses,
    # the whole test run dies instead of printing a summary.
    with open(scrap, "wb") as fh:
        fh.write(converter.SHS_ONE_RUNG)
    user32 = ctypes.WinDLL("user32")
    user32.SetTimer.restype = ctypes.c_size_t
    user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
    user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
    fired = []

    def from_event_loop(hwnd, msg, timer_id, ticks):
        user32.KillTimer(None, timer_id)
        fired.append(drag(studio_like, 1 | 2, drop=True))

    timer_proc = ctypes.WINFUNCTYPE(None, wt.HWND, wt.UINT, ctypes.c_size_t,
                                    wt.DWORD)(from_event_loop)
    app.set_input_text("XIC(old)OTE(old);")
    user32.SetTimer(None, 0, 50, ctypes.cast(timer_proc, ctypes.c_void_p))
    root.after(1000, root.quit)
    root.tk.mainloop()                    # the real loop; tk.Tk.mainloop is patched
    check("a drop delivered from inside the event loop loads without crashing",
          fired == [1] and app.input_pane.get().startswith("// START CONVEYOR 2"),
          (fired, app.input_pane.get()[:30]))


def dialog_text(win) -> str:
    """Every label's text in a dialog, joined."""
    out, todo = [], [win]
    while todo:
        w = todo.pop()
        todo.extend(w.winfo_children())
        if w.winfo_class() == "TLabel":
            out.append(str(w.cget("text")))
    return "\n".join(out)


def problem_report_tests(root, app):
    section("Problem reports")
    folder = converter.crash_dir()
    check("tests use a temporary crash folder, not the real one",
          folder.startswith(tempfile.gettempdir()), folder)
    check("Tk errors go to the app's reporter",
          root.report_callback_exception == app.report_callback_error)
    own_log = os.path.join(folder, f"crash-{os.getpid()}.log")
    check("this run has an armed, empty crash log",
          os.path.exists(own_log) and os.path.getsize(own_log) == 0)

    def boom():
        return 1 / 0

    app.after(0, boom)
    root.update()
    win = app.problem_dialog
    check("an error in a GUI action opens a report", win is not None and win.winfo_exists())
    text = dialog_text(win) if win is not None else ""
    check("the report says the app is still running", "still running" in text)
    check("the report names the error and where it happened",
          "ZeroDivisionError: division by zero" in text and "Where: boom()" in text,
          text[:120])
    log = os.path.join(folder, converter.ERROR_LOG_NAME)
    check("the error is saved to errors.log with its traceback",
          os.path.exists(log) and "ZeroDivisionError" in open(log, encoding="utf-8").read()
          and log in text)
    boxes = [w for w in win.winfo_children()[0].winfo_children() if w.winfo_class() == "Text"]
    check("the dialog shows the full traceback",
          boxes and "Traceback (most recent call last)" in boxes[0].get("1.0", "end"))
    win.destroy()
    app.after(0, boom)                   # the same error again
    root.update()
    check("a repeat of the same error is logged but not shown again",
          not app.problem_dialog.winfo_exists()
          and open(log, encoding="utf-8").read().count("ZeroDivisionError: division") == 2)

    fatal = ("Fatal Python error: PyEval_RestoreThread: the function must be called with "
             "the GIL held\nPython runtime state: initialized\n\nCurrent thread 0x1 "
             "(most recent call first):\n  File \"tkinter\\__init__.py\", line 1505 in mainloop\n")
    with open(os.path.join(folder, "crash-99999.log"), "w", encoding="utf-8") as fh:
        fh.write(fatal)
    open(os.path.join(folder, "crash-99998.log"), "w").close()      # a clean exit's leftover
    reports = converter.collect_crash_reports()
    check("a crashed run's log becomes one crash report",
          len(reports) == 1 and os.path.basename(reports[0][0]).startswith("Crash report ")
          and reports[0][1] == fatal, [os.path.basename(r[0]) for r in reports])
    check("empty logs are cleared, this run's live log is kept",
          not os.path.exists(os.path.join(folder, "crash-99998.log"))
          and not os.path.exists(os.path.join(folder, "crash-99999.log"))
          and os.path.exists(own_log))
    win = app.show_crash_reports(reports)
    root.update()
    text = dialog_text(win)
    check("the next start explains the crash",
          "closed unexpectedly" in text
          and "What went wrong: Fatal Python error: PyEval_RestoreThread" in text, text[:140])
    win.destroy()
    check("crash summary finds Windows exceptions too",
          converter.crash_summary("\nWindows fatal exception: access violation\n\nCurrent")
          == "Windows fatal exception: access violation")

    # A real hard crash, in a process with no console or std handles at all, as
    # the --windowed exe runs when started from Explorer or a shortcut.
    import subprocess
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    appdata = tempfile.mkdtemp(prefix="rungconv-appdata-")
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESTDHANDLES
        si.hStdInput = si.hStdOutput = si.hStdError = 0
        child = subprocess.run(
            [pythonw, os.path.abspath(converter.__file__), "--crash-test"],
            env={**os.environ, "APPDATA": appdata}, startupinfo=si, close_fds=True,
            timeout=60)
        check("--crash-test ends the process the way the drop crash did",
              child.returncode & 0xFFFFFFFF == 0xC0000409, hex(child.returncode & 0xFFFFFFFF))
        real = converter.crash_dir
        converter.crash_dir = lambda: os.path.join(appdata, "Studio5000RungConverter")
        try:
            found = converter.collect_crash_reports()
        finally:
            converter.crash_dir = real
        check("a windowed crash leaves a report with Python's own message",
              len(found) == 1 and converter.crash_summary(found[0][1]).startswith(
                  "Fatal Python error: --crash-test"),
              [converter.crash_summary(t) for _, t in found])
    finally:
        shutil.rmtree(appdata, ignore_errors=True)


def settle(root, seconds=0.5):
    """Run the event loop briefly, so the drop poll gets its turn."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.01)


def main() -> int:
    real_mainloop = tk.Tk.mainloop

    def patched(self, *args):
        try:
            run_tests(self)
        except Exception:
            traceback.print_exc()
            FAILURES.append("UNCAUGHT EXCEPTION IN TEST RUN")
        finally:
            self.destroy()

    tk.Tk.mainloop = patched
    crash_folder = tempfile.mkdtemp(prefix="rungconv-crash-")
    real_crash_dir = converter.crash_dir
    converter.crash_dir = lambda: crash_folder       # never touch the user's reports
    try:
        converter.launch_gui()
        section("Clean exit")
        check("a clean exit deletes this run's crash log",
              not os.path.exists(os.path.join(crash_folder, f"crash-{os.getpid()}.log")),
              os.listdir(crash_folder))
    finally:
        tk.Tk.mainloop = real_mainloop
        converter.crash_dir = real_crash_dir
        shutil.rmtree(crash_folder, ignore_errors=True)

    print("\n" + "-" * 62)
    if FAILURES:
        print(f"{len(FAILURES)} FAILURE(S), {PASSED} passed:\n")
        for failure in FAILURES:
            print("  " + failure)
        return 1
    print(f"All {PASSED} GUI checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
