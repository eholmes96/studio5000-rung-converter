#!/usr/bin/env python3
"""
Studio 5000 / Logix Designer  --  Neutral Text <-> ASCII rung converter.

Single-file Tkinter app.  No external dependencies, no network access, no telemetry.

    python converter.py              # launch the GUI
    python converter.py --selftest   # run the round-trip self-test, exit 0/1
    python converter.py --crash-test # crash on purpose; the next start shows a crash report
    python converter.py --version    # print the version number

Formats
-------
Neutral text   XIC(a)XIO(b)OTE(c);          rungs terminated by ';', branches [leg,leg]
ASCII          SOR XIC a XIO b OTE c EOR    space-delimited, branches BST/NXB/BND

Both formats are emitted as ONE line with no newline characters, because Studio
treats every newline in pasted ASCII as a rung break.

Grounded in:
  * Logix 5000 Controllers Import/Export Reference Manual, 1756-RM014E-EN-P (Nov 2026),
    Chapter 9 "Define a ladder logic routine" -- branch examples (p. 211) and the
    "Neutral text for ladder instructions" table (pp. 211-222).
  * Control-character escape table, 1756-RM014E-EN-P p. 41.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field

APP_TITLE = "Studio 5000 Neutral <-> ASCII Rung Converter"
# Semantic versioning. When it changes, change version_info.txt (the exe's file
# properties) to match -- test_gui.py checks the two agree -- then tag the commit
# v<version>.
__version__ = "1.1.0"

# ---------------------------------------------------------------------------
# USER-EDITABLE INSTRUCTION SET
# ---------------------------------------------------------------------------
# Seeded from the "Neutral text for ladder instructions" table in the Logix 5000
# Controllers Import/Export Reference Manual, publication 1756-RM014D-EN-P
# (September 2025), pages 210-221, and checked against its successor
# 1756-RM014E-EN-P (November 2026), pages 211-222, which lists the same 199
# mnemonics.  That table is the authoritative list of relay
# ladder instructions and their neutral-text formats; it spans the general
# instructions (1756-RM003 / 1756-RM018), the process & drives instructions
# (1756-RM006), the safety instructions, and the motion instructions
# (MOTION-RM002, formerly 1756-RM007).
#
# This set is used ONLY for the ASCII -> Neutral direction, to tell a mnemonic
# apart from an operand.  Neutral -> ASCII never consults it.
#
# >>> ADD YOUR ADD-ON INSTRUCTION (AOI) NAMES TO AOI_INSTRUCTIONS BELOW. <<<
KNOWN_INSTRUCTIONS = [
    "ABL", "ABS", "ACB", "ACL", "ACS", "ADD", "AFI", "AHL", "ALMA", "ALMD", "AND", "ARD",
    "ARL", "ASN", "ATN", "AVC", "AVE", "AWA", "AWT", "BRK", "BSL", "BSR", "BTD", "CBCM",
    "CBIM", "CBSSM", "CLR", "CMP", "CONCAT", "COP", "COS", "CPM", "CPS", "CPT", "CROUT",
    "CSM", "CTD", "CTU", "DCM", "DCS", "DCSRT", "DCST", "DCSTL", "DCSTM", "DDT", "DEG",
    "DELETE", "DIN", "DIV", "DTOS", "DTR", "ENPEN", "EOT", "EPMS", "EQU", "ESTOP", "EVENT",
    "FAL", "FBC", "FFL", "FFU", "FIND", "FLL", "FOR", "FPMS", "FRD", "FSBM", "FSC", "GEQ",
    "GRT", "GSV", "INSERT", "IOT", "JMP", "JSR", "JXR", "LBL", "LC", "LEQ", "LES", "LFL",
    "LFU", "LIM", "LN", "LOG", "LOWER", "MAAT", "MAFR", "MAG", "MAH", "MAHD", "MAJ", "MAM",
    "MAOC", "MAPC", "MAR", "MAS", "MASD", "MASR", "MATC", "MAW", "MCCD", "MCCM", "MCCP",
    "MCD", "MCLM", "MCR", "MCS", "MCSD", "MCSR", "MCSV", "MCT", "MCTP", "MDF", "MDO",
    "MDOC", "MDR", "MDW", "MEQ", "MGS", "MGSD", "MGSP", "MGSR", "MID", "MMVC", "MOD", "MOV",
    "MRAT", "MRHD", "MRP", "MSF", "MSG", "MSO", "MUL", "MVC", "MVM", "NEG", "NEQ", "NOP",
    "NOT", "ONS", "OR", "OSF", "OSR", "OTE", "OTL", "OTU", "PATT", "PCLF", "PCMD", "PDET",
    "PFL", "PID", "POVR", "PPD", "PRNP", "PSC", "PXRQ", "RAD", "RES", "RET", "RIN", "ROUT",
    "RTO", "RTOS", "SBR", "SFP", "SFR", "SIN", "SIZE", "SMAT", "SQI", "SQL", "SQO", "SQR",
    "SRT", "SSV", "STD", "STOD", "STOR", "SUB", "SWPB", "TAN", "THRS", "THRSE", "TND", "TOD",
    "TOF", "TON", "TRN", "TSAM", "TSSM", "UID", "UIE", "UPPER", "XIC", "XIO", "XOR", "XPY",
]

# Add your project's Add-On Instructions here. Anything listed is treated as a
# mnemonic with no warning.
#
# This matters ONLY for ASCII -> Neutral. An AOI name shaped like a tag -- with
# underscores and lowercase, e.g. Example_Aoi_1 -- is otherwise read as an operand
# and folded into the preceding instruction, silently and with no warning (only
# after an instruction in FIXED_OPERAND_COUNT is it caught and warned about). Add
# every AOI your routines call and that stops happening.
#
# Left empty by default: the tool ships knowing only the standard Rockwell
# instruction set, so no site-specific AOI names live in this file.
AOI_INSTRUCTIONS: list[str] = [
]

# ---------------------------------------------------------------------------
# Logix Designer v36 mnemonic changes
# ---------------------------------------------------------------------------
# v36 renamed 16 instructions to conform to IEC 61131-3 and PLCopen. Studio v36+
# emits the NEW spelling when you copy rungs; older projects and exports carry
# the legacy one. Both are accepted here, and neither is ever rewritten -- the
# converter reproduces whichever spelling you gave it.
#
# Source: Studio 5000 Logix Designer online help, Instruction Set >
# "Updated instruction mnemonics" (v37 docset), which tabulates
# "Mnemonic in versions v35 and earlier" against "Mnemonic in versions v36 and later".
#
# Note: the import/export manual (1756-RM014D, Sept 2025, and 1756-RM014E, Nov
# 2026) still lists only the
# legacy spellings in its neutral-text table, so KNOWN_INSTRUCTIONS above -- which
# is extracted from that table -- does not include these. See the README.
V36_MNEMONIC_UPDATES = {
    "ACS": "ACOS",      # Arc cosine
    "ASN": "ASIN",      # Arc sine
    "ATN": "ATAN",      # Arc tangent
    "TOD": "TO_BCD",    # Convert to BCD
    "FRD": "BCD_TO",    # Convert to integer
    "EQU": "EQ",        # Equal to
    "GRT": "GT",        # Greater than
    "GEQ": "GE",        # Greater than or equal to
    "LEQ": "LE",        # Less than or equal to
    "LES": "LT",        # Less than
    "LIM": "LIMIT",     # Limit
    "MOV": "MOVE",      # Move
    "NEQ": "NE",        # Not equal to
    "SQR": "SQRT",      # Square root
    "TRN": "TRUNC",     # Truncate
    "XPY": "EXPT",      # X to the power of Y
}

INSTRUCTION_SET = (set(KNOWN_INSTRUCTIONS)
                   | set(V36_MNEMONIC_UPDATES.values())
                   | set(AOI_INSTRUCTIONS))

# Instructions whose last operand is a free-form *expression* that may contain
# spaces, e.g. CPT(dest,ValueA / (ValueB *100)).  Because ASCII is space-delimited,
# Studio wraps such an operand in double quotes:
#
#     CPT Drive1.Status.Current "_Drive1:I.OutputCurrent / (Drive1.Config.MotorFLA *100)"
#
# The value below is the number of ordinary operands that come BEFORE the
# expression, taken from the "Neutral text for ladder instructions" table in
# 1756-RM014E-EN-P pp. 211-222:
#
#     CMP(expression)                                        -> 0
#     CPT(destination,expression)                            -> 1
#     FSC(control,length,position,mode,expression)           -> 4
#     FAL(control,length,position,mode,destination,expression) -> 5
#
# It is used only to re-assemble an expression that arrives UNQUOTED in ASCII
# input. Correctly quoted input needs no arity knowledge at all.
EXPRESSION_OPERAND_INDEX = {
    "CMP": 0,
    "CPT": 1,
    "FSC": 4,
    "FAL": 5,
}

# Instructions that take a FIXED number of operands. Used only for ASCII ->
# Neutral, to catch an unregistered tag-shaped AOI name being folded into the
# instruction before it:
#
#     SOR XIC Motor_On Example_Aoi_1 Tag_A Tag_B EOR
#
# XIC takes one operand, so Example_Aoi_1 cannot be its second one. When a
# surplus token is shaped like a Logix name (letters, digits, underscores, not
# starting with a digit) it is read as the next instruction and a warning names
# the rung. Otherwise it stays an operand and the warning still names the rung.
#
# Every entry is the operand count of that instruction's format in the
# "Neutral text for ladder instructions" table of 1756-RM014E-EN-P (November
# 2026, supersedes RM014D), pp. 211-222, with the page it is on. That table
# lists the same 199 mnemonics as KNOWN_INSTRUCTIONS. Extracted 2026-12-01 and
# cross-checked with three separate text extractions of the PDF.
#
# Seven are left out on purpose:
#   JSR, SBR, RET  - their operand lists vary (input_1,...input_n).
#   CMP, CPT, FAL, FSC - an unquoted expression arrives as extra tokens that
#                    _rejoin_expression_operands puts back together.
# The v36 spellings (MOVE, GT, ...) are not in the table, so they have no entry.
#
# A count that is too low would split valid rungs (always with a warning), so
# change an entry only from the table.
FIXED_OPERAND_COUNT = {
    "ABL": 3,     # p. 211
    "ABS": 2,     # p. 212
    "ACB": 3,     # p. 212
    "ACL": 3,     # p. 212
    "ACS": 2,     # p. 212
    "ADD": 3,     # p. 212
    "AFI": 0,     # p. 212
    "AHL": 5,     # p. 212
    "ALMA": 5,    # p. 212
    "ALMD": 5,    # p. 212
    "AND": 3,     # p. 212
    "ARD": 5,     # p. 212
    "ARL": 5,     # p. 212
    "ASN": 2,     # p. 212
    "ATN": 2,     # p. 212
    "AVC": 12,    # p. 212
    "AVE": 6,     # p. 212
    "AWA": 5,     # p. 212
    "AWT": 5,     # p. 212
    "BRK": 0,     # p. 212
    "BSL": 4,     # p. 212
    "BSR": 4,     # p. 213
    "BTD": 5,     # p. 213
    "CBCM": 14,   # p. 213
    "CBIM": 11,   # p. 213
    "CBSSM": 11,  # p. 213
    "CLR": 1,     # p. 213
    "CONCAT": 3,  # p. 213
    "COP": 3,     # p. 213
    "COS": 2,     # p. 213
    "CPM": 10,    # p. 213
    "CPS": 3,     # p. 213
    "CROUT": 9,   # p. 213
    "CSM": 8,     # p. 213
    "CTD": 3,     # p. 213
    "CTU": 3,     # p. 213
    "DCM": 8,     # p. 213
    "DCS": 10,    # p. 214
    "DCSRT": 9,   # p. 214
    "DCST": 11,   # p. 214
    "DCSTL": 14,  # p. 214
    "DCSTM": 15,  # p. 214
    "DDT": 9,     # p. 214
    "DEG": 2,     # p. 214
    "DELETE": 4,  # p. 214
    "DIN": 6,     # p. 214
    "DIV": 3,     # p. 214
    "DTOS": 2,    # p. 214
    "DTR": 3,     # p. 214
    "ENPEN": 6,   # p. 214
    "EOT": 1,     # p. 214
    "EPMS": 12,   # p. 214
    "EQU": 2,     # p. 214
    "ESTOP": 6,   # p. 215
    "EVENT": 1,   # p. 215
    "FBC": 9,     # p. 215
    "FFL": 5,     # p. 215
    "FFU": 5,     # p. 215
    "FIND": 4,    # p. 215
    "FLL": 3,     # p. 215
    "FOR": 5,     # p. 215
    "FPMS": 7,    # p. 215
    "FRD": 2,     # p. 215
    "FSBM": 19,   # p. 215
    "GEQ": 2,     # p. 215
    "GRT": 2,     # p. 215
    "GSV": 4,     # p. 215
    "INSERT": 4,  # p. 215
    "IOT": 1,     # p. 215
    "JMP": 1,     # p. 215
    "JXR": 4,     # p. 215
    "LBL": 1,     # p. 216
    "LC": 8,      # p. 216
    "LEQ": 2,     # p. 216
    "LES": 2,     # p. 216
    "LFL": 5,     # p. 216
    "LFU": 5,     # p. 216
    "LIM": 3,     # p. 216
    "LN": 2,      # p. 216
    "LOG": 2,     # p. 216
    "LOWER": 2,   # p. 216
    "MAAT": 2,    # p. 216
    "MAFR": 2,    # p. 216
    "MAG": 12,    # p. 216
    "MAH": 2,     # p. 216
    "MAHD": 4,    # p. 216
    "MAJ": 12,    # p. 216
    "MAM": 13,    # p. 216
    "MAOC": 14,   # p. 216
    "MAPC": 13,   # p. 217
    "MAR": 6,     # p. 217
    "MAS": 6,     # p. 217
    "MASD": 2,    # p. 217
    "MASR": 2,    # p. 217
    "MATC": 8,    # p. 217
    "MAW": 4,     # p. 217
    "MCCD": 13,   # p. 217
    "MCCM": 17,   # p. 217
    "MCCP": 6,    # p. 217
    "MCD": 12,    # p. 217
    "MCLM": 14,   # p. 217
    "MCR": 0,     # p. 217
    "MCS": 6,     # p. 218
    "MCSD": 2,    # p. 218
    "MCSR": 2,    # p. 218
    "MCSV": 6,    # p. 218
    "MCT": 5,     # p. 218
    "MCTP": 8,    # p. 218
    "MDF": 2,     # p. 218
    "MDO": 4,     # p. 218
    "MDOC": 4,    # p. 218
    "MDR": 2,     # p. 218
    "MDW": 2,     # p. 218
    "MEQ": 3,     # p. 218
    "MGS": 3,     # p. 218
    "MGSD": 2,    # p. 218
    "MGSP": 2,    # p. 218
    "MGSR": 2,    # p. 218
    "MID": 4,     # p. 218
    "MMVC": 10,   # p. 218
    "MOD": 3,     # p. 218
    "MOV": 2,     # p. 218
    "MRAT": 2,    # p. 218
    "MRHD": 3,    # p. 218
    "MRP": 5,     # p. 218
    "MSF": 2,     # p. 219
    "MSG": 1,     # p. 219
    "MSO": 2,     # p. 219
    "MUL": 3,     # p. 219
    "MVC": 9,     # p. 219
    "MVM": 3,     # p. 219
    "NEG": 2,     # p. 219
    "NEQ": 2,     # p. 219
    "NOP": 0,     # p. 219
    "NOT": 2,     # p. 219
    "ONS": 1,     # p. 219
    "OR": 3,      # p. 219
    "OSF": 2,     # p. 219
    "OSR": 2,     # p. 219
    "OTE": 1,     # p. 219
    "OTL": 1,     # p. 219
    "OTU": 1,     # p. 219
    "PATT": 2,    # p. 219
    "PCLF": 1,    # p. 219
    "PCMD": 3,    # p. 219
    "PDET": 1,    # p. 219
    "PFL": 1,     # p. 219
    "PID": 7,     # p. 219
    "POVR": 3,    # p. 219
    "PPD": 0,     # p. 219
    "PRNP": 0,    # p. 220
    "PSC": 0,     # p. 220
    "PXRQ": 3,    # p. 220
    "RAD": 2,     # p. 220
    "RES": 1,     # p. 220
    "RIN": 6,     # p. 220
    "ROUT": 6,    # p. 220
    "RTO": 3,     # p. 220
    "RTOS": 2,    # p. 220
    "SFP": 2,     # p. 220
    "SFR": 2,     # p. 220
    "SIN": 2,     # p. 220
    "SIZE": 3,    # p. 220
    "SMAT": 7,    # p. 220
    "SQI": 6,     # p. 220
    "SQL": 5,     # p. 220
    "SQO": 6,     # p. 220
    "SQR": 2,     # p. 220
    "SRT": 5,     # p. 220
    "SSV": 4,     # p. 220
    "STD": 6,     # p. 220
    "STOD": 2,    # p. 220
    "STOR": 2,    # p. 221
    "SUB": 3,     # p. 221
    "SWPB": 3,    # p. 221
    "TAN": 2,     # p. 221
    "THRS": 8,    # p. 221
    "THRSE": 10,  # p. 221
    "TND": 0,     # p. 221
    "TOD": 2,     # p. 221
    "TOF": 3,     # p. 221
    "TON": 3,     # p. 221
    "TRN": 2,     # p. 221
    "TSAM": 14,   # p. 221
    "TSSM": 15,   # p. 221
    "UID": 0,     # p. 221
    "UIE": 0,     # p. 221
    "UPPER": 2,   # p. 221
    "XIC": 1,     # p. 221
    "XIO": 1,     # p. 221
    "XOR": 3,     # p. 222
    "XPY": 3,     # p. 222
}

# A Logix tag or instruction name: letters, digits and underscores, not starting
# with a digit. Only a token of this shape can be split off as an instruction.
LOGIX_NAME_SHAPE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# ---------------------------------------------------------------------------
# Structural tokens
# ---------------------------------------------------------------------------
TOK_SOR, TOK_EOR = "SOR", "EOR"
TOK_BST, TOK_NXB, TOK_BND = "BST", "NXB", "BND"
STRUCTURAL = {TOK_SOR, TOK_EOR, TOK_BST, TOK_NXB, TOK_BND}

# ---------------------------------------------------------------------------
# Syntax highlighting
# ---------------------------------------------------------------------------
# Token categories the panes colour. Tags and ordinary operands are deliberately
# NOT a category -- they render in the pane's normal text colour, which keeps a
# dense routine readable. Every colour here is user-configurable at runtime via
# View > Syntax colours...
TAG_RUNG = "rung"
TAG_BRANCH = "branch"
TAG_INSTRUCTION = "instruction"
TAG_AOI = "aoi"
TAG_LITERAL = "literal"
TAG_EXPRESSION = "expression"
TAG_COMMENT = "comment"

SYNTAX_CATEGORIES = (TAG_RUNG, TAG_BRANCH, TAG_INSTRUCTION, TAG_AOI,
                     TAG_LITERAL, TAG_EXPRESSION, TAG_COMMENT)

# Not a syntax category: a background tag marking the other occurrences of the
# current find term, so the active (blue) match stays distinguishable from them.
TAG_FIND_ALL = "find_all"

DEFAULT_SYNTAX_COLORS = {
    TAG_RUNG: "#5F5E5A",         # SOR EOR ;
    TAG_BRANCH: "#534AB7",       # BST NXB BND [ , ]
    TAG_INSTRUCTION: "#185FA5",  # XIC OTE CPT ... including compute
    TAG_AOI: "#A32D2D",          # mnemonic not in the known set
    TAG_LITERAL: "#3B6D11",      # 5000, 16#000F, 'text'
    TAG_EXPRESSION: "#854F0B",   # the CPT/CMP/FAL/FSC expression operand
    TAG_COMMENT: "#1B5E20",      # // rung comment lines (dark green)
}

SYNTAX_LABELS = {
    TAG_RUNG: "Rung",
    TAG_BRANCH: "Branch",
    TAG_INSTRUCTION: "Instruction",
    TAG_AOI: "AOI / unknown",
    TAG_LITERAL: "Raw value",
    TAG_EXPRESSION: "Quoted expression",
    TAG_COMMENT: "Rung comment",
}

SYNTAX_HINTS = {
    TAG_RUNG: "SOR   EOR   ;",
    TAG_BRANCH: "BST   NXB   BND   [  ,  ]",
    TAG_INSTRUCTION: "XIC   OTE   TON   CPT",
    TAG_AOI: "mnemonic not in the known set",
    TAG_LITERAL: "5000   16#000F   'text'",
    TAG_EXPRESSION: "the CPT / CMP / FAL / FSC expression",
    TAG_COMMENT: "// a line above its rung",
}

# ---------------------------------------------------------------------------
# Rung comments
# ---------------------------------------------------------------------------
# Studio's plain-text copy carries no comments, but its rung scrap file (.shs,
# see the "Studio rung scrap files" section below) does. In the panes a comment
# is shown as lines starting with "//" directly ABOVE the rung it belongs to.
# Only a whole line counts: "//" after logic on the same line is not a comment.
# A comment belongs to the rung that the next piece of logic after it is part of.
COMMENT_PREFIX = "//"
COMMENT_LINE = re.compile(r"(?m)^[ \t]*//.*$")


def _comment_starts_here(text: str, i: int) -> bool:
    """True if text[i:] begins a comment line: '//' with only spaces/tabs before
    it on its line."""
    if not text.startswith(COMMENT_PREFIX, i):
        return False
    j = i - 1
    while j >= 0 and text[j] in " \t":
        j -= 1
    return j < 0 or text[j] == "\n"


def _scan_comment_line(text: str, i: int) -> tuple[str, int]:
    """Read the comment line starting at text[i] == '/'. Returns the comment text
    (prefix and one following space removed, trailing CR dropped) and the index
    of the line's terminating newline (or len(text))."""
    end = text.find("\n", i)
    if end < 0:
        end = len(text)
    body = text[i + len(COMMENT_PREFIX):end].rstrip("\r")
    if body.startswith(" "):
        body = body[1:]
    return body, end


def comment_display_lines(comment: str) -> list[str]:
    """Pane lines for one rung comment: '// ' before every line of it."""
    return [(COMMENT_PREFIX + " " + line) if line else COMMENT_PREFIX
            for line in comment.split("\n")]


def _with_comments(lines: list[str], comments: list[str | None]) -> list[str]:
    """Interleave each rung's comment lines above the rung's own line."""
    out: list[str] = []
    for line, comment in zip(lines, comments):
        if comment is not None:
            out.extend(comment_display_lines(comment))
        out.append(line)
    return out

# A raw value: decimal, float, exponent, or a radix-prefixed Logix literal
# (2#0000_1111, 8#017, 16#000F). Quoted strings are handled separately.
LITERAL_SHAPE = re.compile(
    r"^[-+]?(?:\d+#[0-9A-Fa-f_]+|\d+(?:\.\d*)?(?:[eE][-+]?\d+)?|\.\d+)$"
)


def _is_literal(operand: str) -> bool:
    return bool(operand) and (operand.startswith("'")
                              or bool(LITERAL_SHAPE.match(operand)))


def _operand_category(mnemonic: str, index: int, operand: str) -> str | None:
    """Highlight category for one operand, or None to leave it as plain text."""
    expr_at = EXPRESSION_OPERAND_INDEX.get(mnemonic)
    if expr_at is not None and index >= expr_at:
        return TAG_EXPRESSION
    if _is_literal(operand):
        return TAG_LITERAL
    return None


# Characters that end a "word", for double-click selection and for Ctrl+Left/Right
# (with or without Shift) in both panes.
#
# Tcl on Windows defines a word as any run of non-whitespace, so in neutral text --
# which has no spaces at all -- Tk's own double-click selects the entire rung and
# Ctrl+Right jumps over it. These delimiters stop both at one operand, mnemonic or
# member name instead.
#
# '.' is a delimiter by request, so each part of a member path is its own word:
# Pump_01_Motor.HMI_Start_PB is two words. ':' is deliberately NOT one, so a module
# address such as Local:1:I stays one word.
WORD_DELIMITERS = frozenset(" \t\r\n()[],;\"'.")

# A mnemonic looks like a short all-caps token, optionally with a trailing digit.
MNEMONIC_SHAPE = re.compile(r"^[A-Z]{2,4}[0-9]?$")
ASCII_KEYWORD = re.compile(r"\b(?:SOR|EOR|BST|NXB|BND)\b")
NEUTRAL_CALL = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\s*\(")


# ---------------------------------------------------------------------------
# Limits and errors
# ---------------------------------------------------------------------------
# The emitters recurse once per branch level, so unbounded nesting would hit
# Python's recursion limit (~994 here) and raise deep inside a conversion. Real
# ladder never approaches this -- Studio's own nesting limit is far lower -- so
# anything past the cap means the input is not ladder text. Refusing loudly beats
# crashing, and beats emitting something structurally different from the input.
MAX_BRANCH_DEPTH = 100


class ConversionError(Exception):
    """Input cannot be converted safely. Carries a message fit to show the user."""


# ---------------------------------------------------------------------------
# Rung model
# ---------------------------------------------------------------------------
@dataclass
class Instruction:
    mnemonic: str
    operands: list[str] = field(default_factory=list)


@dataclass
class Branch:
    legs: list[list] = field(default_factory=lambda: [[]])


@dataclass
class Raw:
    """Unrecognized non-logic text, passed through untouched with a soft warning."""
    text: str


# ---------------------------------------------------------------------------
# Neutral text parsing
# ---------------------------------------------------------------------------
def _scan_string_literal(text: str, i: int) -> tuple[str, int]:
    """Scan a Logix single-quoted string starting at text[i] == "'".

    Inside a string, '$' escapes the next character: $$ = literal $, $' = quote,
    $Q, $L, $N, $P, $R, $T, and $xxxx hex. 1756-RM014E-EN-P p. 41 gives this
    table for descriptions; the scanner applies it to string operands as well.
    Returns the literal including both quotes, and the index just past it.
    """
    out = [text[i]]
    i += 1
    n = len(text)
    while i < n:
        c = text[i]
        if c == "$" and i + 1 < n:
            out.append(c)
            out.append(text[i + 1])
            i += 2
            continue
        out.append(c)
        i += 1
        if c == "'":
            break
    return "".join(out), i


def _scan_operands(text: str, i: int) -> tuple[list[str], list[tuple[int, int]], int]:
    """Scan an operand list. text[i] must be '('.

    Returns (operands, positions, index past ')'), where positions[k] is the
    (start, end) offset of operands[k] in `text`, whitespace excluded, for
    syntax highlighting.

    Operand separators are commas at paren-depth 1 AND bracket-depth 0, so that
    multi-dimensional array subscripts (Tag[1,2]), nested expressions
    (CPT(dst,(a+b)*c)) and string literals ('a,b') are preserved verbatim.
    """
    n = len(text)
    depth = 0        # parenthesis depth
    bdepth = 0       # bracket depth, within the current operand
    raw: list[tuple[str, int]] = []   # (text, start offset) per operand
    buf: list[str] = []
    start = i + 1
    while i < n:
        c = text[i]
        if c == "'":
            lit, i = _scan_string_literal(text, i)
            buf.append(lit)
            continue
        if c == "(":
            depth += 1
            if depth > 1:
                buf.append(c)
            else:
                start = i + 1
            i += 1
            continue
        if c == ")":
            depth -= 1
            if depth == 0:
                raw.append(("".join(buf), start))
                i += 1
                break
            buf.append(c)
            i += 1
            continue
        if c == "[":
            bdepth += 1
            buf.append(c)
            i += 1
            continue
        if c == "]":
            bdepth = max(0, bdepth - 1)
            buf.append(c)
            i += 1
            continue
        if c == "," and depth == 1 and bdepth == 0:
            raw.append(("".join(buf), start))
            buf = []
            i += 1
            start = i
            continue
        buf.append(c)
        i += 1
    else:
        # Ran off the end without a closing paren.
        raw.append(("".join(buf), start))

    operands: list[str] = []
    positions: list[tuple[int, int]] = []
    for chunk, chunk_start in raw:
        stripped = chunk.strip()
        lead = len(chunk) - len(chunk.lstrip())
        operands.append(stripped)
        positions.append((chunk_start + lead, chunk_start + lead + len(stripped)))

    if len(operands) == 1 and operands[0] == "":
        operands, positions = [], []    # MNEMONIC() -> zero operands
    return operands, positions, i


def parse_neutral(text: str) -> tuple[list[list], list[str]]:
    rungs, warnings, _, _ = _parse_neutral(text)
    return rungs, warnings


def _parse_neutral(text: str) -> tuple[list[list], list[str], list[tuple[int, int, str]],
                                       list[str | None]]:
    """Parse neutral text into a list of rungs. Stack-based; newlines are whitespace.

    Also returns highlight spans as (start, end, category) offsets into `text`, and
    one comment per rung (None where the rung has none) from '//' lines.
    """
    warnings: list[str] = []
    rungs: list[list] = []
    spans: list[tuple[int, int, str]] = []
    pending: list[str] = []                  # comment lines not yet given a rung
    comments: dict[int, list[str]] = {}

    def attach_comment() -> None:
        # Logic is about to land in rung number len(rungs): it owns the comment.
        if pending:
            comments.setdefault(len(rungs), []).extend(pending)
            pending.clear()

    rung: list = []
    branch_stack: list[Branch] = []
    target_stack: list[list] = [rung]   # where the next element is appended

    def end_rung() -> None:
        nonlocal rung, target_stack
        if branch_stack:
            warnings.append("Unclosed branch '[' before end of rung - auto-closed.")
            branch_stack.clear()
        rungs.append(rung)
        rung = []
        target_stack = [rung]

    i, n = 0, len(text)
    stray: list[str] = []

    def flush_stray() -> None:
        if stray:
            blob = "".join(stray).strip()
            if blob:
                target_stack[-1].append(Raw(blob))
                warnings.append(f"Unrecognized text passed through: {blob[:60]!r}")
            stray.clear()

    while i < n:
        c = text[i]

        if c.isspace():
            i += 1
            continue

        if c == "/" and _comment_starts_here(text, i):
            flush_stray()
            body, end = _scan_comment_line(text, i)
            spans.append((i, end, TAG_COMMENT))
            pending.append(body)
            i = end
            continue

        attach_comment()

        if c == "[":
            flush_stray()
            if len(branch_stack) >= MAX_BRANCH_DEPTH:
                raise ConversionError(
                    f"Branch nesting goes deeper than {MAX_BRANCH_DEPTH} levels "
                    f"(at character {i:,}). Studio never produces ladder this deeply "
                    f"nested, so this usually means the input is not rung text."
                )
            spans.append((i, i + 1, TAG_BRANCH))
            br = Branch(legs=[[]])
            target_stack[-1].append(br)
            branch_stack.append(br)
            target_stack.append(br.legs[0])
            i += 1
            continue

        if c == ",":
            flush_stray()
            if branch_stack:
                spans.append((i, i + 1, TAG_BRANCH))
                br = branch_stack[-1]
                br.legs.append([])
                target_stack[-1] = br.legs[-1]
            else:
                warnings.append("Comma outside a branch - passed through.")
                stray.append(c)
            i += 1
            continue

        if c == "]":
            flush_stray()
            if branch_stack:
                spans.append((i, i + 1, TAG_BRANCH))
                branch_stack.pop()
                target_stack.pop()
            else:
                warnings.append("Unmatched ']' - ignored.")
            i += 1
            continue

        if c == ";":
            flush_stray()
            spans.append((i, i + 1, TAG_RUNG))
            end_rung()
            i += 1
            continue

        if c.isalnum() or c == "_":
            j = i
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            mnemonic = text[i:j]
            k = j
            while k < n and text[k].isspace():
                k += 1
            if k < n and text[k] == "(":
                # RM014 shows some instructions with a space before '(' e.g. "ALMA (...)".
                operands, positions, end = _scan_operands(text, k)
                flush_stray()
                spans.append((i, j, TAG_INSTRUCTION if mnemonic in INSTRUCTION_SET
                              else TAG_AOI))
                for idx, (operand, (op_start, op_end)) in enumerate(
                        zip(operands, positions)):
                    category = _operand_category(mnemonic, idx, operand)
                    if category:
                        spans.append((op_start, op_end, category))
                i = end
                target_stack[-1].append(Instruction(mnemonic, operands))
            else:
                warnings.append(
                    f"'{mnemonic}' has no operand list in neutral text - treated as "
                    f"a zero-operand instruction."
                )
                flush_stray()
                spans.append((i, j, TAG_INSTRUCTION if mnemonic in INSTRUCTION_SET
                              else TAG_AOI))
                target_stack[-1].append(Instruction(mnemonic, []))
                i = j
            continue

        stray.append(c)
        i += 1

    flush_stray()
    if rung:
        warnings.append("Last rung had no terminating ';' - added.")
        end_rung()
    if pending:
        warnings.append(_ORPHAN_COMMENT_WARNING)

    rung_comments = _comment_list(comments, len(rungs))
    _strip_trailing_empty_rung(rungs, rung_comments)
    return rungs, warnings, spans, rung_comments


# ---------------------------------------------------------------------------
# ASCII parsing
# ---------------------------------------------------------------------------
def classify_token(tok: str) -> bool:
    """True if tok should be read as a mnemonic, False if it is an operand.

    The built-in instruction set is authoritative; the shape heuristic is only a
    fallback for tokens not in it (i.e. Add-On Instructions).
    """
    if tok in INSTRUCTION_SET:
        return True
    return bool(MNEMONIC_SHAPE.match(tok))


def _tokenize_ascii(text: str, warnings: list[str]) -> list[tuple[str, str, int, int]]:
    """Split ASCII text into (kind, token, start, end) tuples, kind being "word",
    "quoted" or "comment".

    A double-quoted run is one token no matter how much whitespace it contains,
    which is how an expression operand such as
    "_Drive1:I.OutputCurrent / (Drive1.Config.MotorFLA *100)" survives. A quoted token
    is always an operand and is never classified as a mnemonic. Offsets span the
    quotes as well, so highlighting covers the whole literal. A "comment" token is
    a whole '//' line; its text has the prefix removed.
    """
    tokens: list[tuple[str, str, int, int]] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
            continue
        if c == "/" and _comment_starts_here(text, i):
            body, end = _scan_comment_line(text, i)
            tokens.append(("comment", body, i, end))
            i = end
            continue
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 1
            if j >= n:
                warnings.append("Unterminated double quote - text to end of input "
                                "was read as one operand.")
                tokens.append(("quoted", text[i + 1:], i, n))
                break
            tokens.append(("quoted", text[i + 1:j], i, j + 1))
            i = j + 1
            continue
        j = i
        while j < n and not text[j].isspace():
            j += 1
        tokens.append(("word", text[i:j], i, j))
        i = j
    return tokens


def _operands_text(mnemonic: str) -> str:
    """'1 operand' / '3 operands' for a FIXED_OPERAND_COUNT instruction."""
    count = FIXED_OPERAND_COUNT[mnemonic]
    return f"{count} operand" + ("" if count == 1 else "s")


def _rejoin_expression_operands(elements: list, warnings: list[str]) -> None:
    """Repair an expression operand that arrived in ASCII without quotes.

    An unquoted `CPT dest A / (B *100)` tokenizes into four operands. For the
    instructions in EXPRESSION_OPERAND_INDEX the expression is always the final
    parameter, so any surplus operands belong to it and are re-joined.
    """
    for el in elements:
        if isinstance(el, Branch):
            for leg in el.legs:
                _rejoin_expression_operands(leg, warnings)
        elif isinstance(el, Instruction):
            idx = EXPRESSION_OPERAND_INDEX.get(el.mnemonic)
            if idx is not None and len(el.operands) > idx + 1:
                el.operands[idx:] = [" ".join(el.operands[idx:])]
                warnings.append(
                    f"{el.mnemonic} expression was not quoted in the ASCII input; "
                    f"re-joined it into one operand. Runs of whitespace inside the "
                    f"expression are collapsed to single spaces."
                )


def parse_ascii(text: str) -> tuple[list[list], list[str]]:
    rungs, warnings, _, _ = _parse_ascii(text)
    return rungs, warnings


def _parse_ascii(text: str) -> tuple[list[list], list[str], list[tuple[int, int, str]],
                                     list[str | None]]:
    """Parse ASCII text into a list of rungs.

    Rung boundaries come only from tokens, never from newlines: a rung ends at
    EOR or at the next SOR, whichever comes first.

    Also returns highlight spans as (start, end, category) offsets into `text`, and
    one comment per rung (None where the rung has none) from '//' lines.
    """
    warnings: list[str] = []
    unknown: list[str] = []
    rungs: list[list] = []
    spans: list[tuple[int, int, str]] = []
    pending: list[str] = []                  # comment lines not yet given a rung
    comments: dict[int, list[str]] = {}

    def attach_comment() -> None:
        # The open rung is not in `rungs` yet, so its number is len(rungs).
        if pending:
            comments.setdefault(len(rungs), []).extend(pending)
            pending.clear()

    rung: list | None = None
    branch_stack: list[Branch] = []
    target_stack: list[list] = []
    current: Instruction | None = None
    # Operands the current instruction is still guaranteed to take before its
    # expression. While this is non-zero, a mnemonic-shaped token such as the
    # FAL/FSC mode operand ALL or INC must be read as an operand, not as an
    # instruction.
    forced_operands = 0

    def open_rung() -> None:
        nonlocal rung, target_stack, current, forced_operands
        if rung is None:
            rung = []
            target_stack = [rung]
            branch_stack.clear()
            current = None
            forced_operands = 0

    def close_rung() -> None:
        nonlocal rung, target_stack, current, forced_operands
        if rung is not None:
            if branch_stack:
                warnings.append("Unclosed BST before end of rung - auto-closed.")
                branch_stack.clear()
            rungs.append(rung)
            rung = None
            target_stack = []
            current = None
            forced_operands = 0

    def is_surplus_operand() -> bool:
        # True when the current instruction already has every operand it takes.
        limit = FIXED_OPERAND_COUNT.get(current.mnemonic)
        return limit is not None and len(current.operands) == limit

    def warn_surplus(shown: str) -> None:
        # The open rung is not in `rungs` yet, so its number is len(rungs).
        warnings.append(
            f"Rung {len(rungs)}: {current.mnemonic} takes "
            f"{_operands_text(current.mnemonic)} but has more ({shown} is extra) "
            f"- verify this rung."
        )

    for kind, tok, start, end in _tokenize_ascii(text, warnings):
        if kind == "comment":
            spans.append((start, end, TAG_COMMENT))
            pending.append(tok)
            continue

        if kind == "quoted":
            # A quoted token is an operand by definition, never a mnemonic.
            open_rung()
            attach_comment()
            spans.append((start, end, TAG_EXPRESSION))
            if current is None:
                warnings.append(f"Quoted operand {tok!r} had no preceding instruction "
                                f"- passed through.")
                target_stack[-1].append(Raw(tok))
            else:
                if is_surplus_operand():
                    warn_surplus(text[start:end])
                current.operands.append(tok)
                forced_operands = 0
            continue

        if tok == TOK_SOR:
            close_rung()
            open_rung()
            attach_comment()
            current = None
            forced_operands = 0
            spans.append((start, end, TAG_RUNG))
            continue

        if tok == TOK_EOR:
            open_rung()
            attach_comment()
            close_rung()
            spans.append((start, end, TAG_RUNG))
            continue

        open_rung()
        attach_comment()

        if tok == TOK_BST:
            current = None
            forced_operands = 0
            if len(branch_stack) >= MAX_BRANCH_DEPTH:
                raise ConversionError(
                    f"BST nesting goes deeper than {MAX_BRANCH_DEPTH} levels "
                    f"(at character {start:,}). Studio never produces ladder this "
                    f"deeply nested, so this usually means the input is not rung text."
                )
            spans.append((start, end, TAG_BRANCH))
            br = Branch(legs=[[]])
            target_stack[-1].append(br)
            branch_stack.append(br)
            target_stack.append(br.legs[0])
            continue

        if tok == TOK_NXB:
            current = None
            forced_operands = 0
            spans.append((start, end, TAG_BRANCH))
            if branch_stack:
                br = branch_stack[-1]
                br.legs.append([])
                target_stack[-1] = br.legs[-1]
            else:
                warnings.append("NXB outside a branch - ignored.")
            continue

        if tok == TOK_BND:
            current = None
            forced_operands = 0
            spans.append((start, end, TAG_BRANCH))
            if branch_stack:
                branch_stack.pop()
                target_stack.pop()
            else:
                warnings.append("Unmatched BND - ignored.")
            continue

        # A token inside an instruction's guaranteed operand prefix is an operand
        # even when it is shaped like a mnemonic (FAL/FSC modes ALL, INC, ...).
        is_mnemonic = classify_token(tok) if forced_operands == 0 else False

        if is_mnemonic:
            current = Instruction(tok, [])
            target_stack[-1].append(current)
            forced_operands = EXPRESSION_OPERAND_INDEX.get(tok, 0)
            known = tok in INSTRUCTION_SET
            spans.append((start, end, TAG_INSTRUCTION if known else TAG_AOI))
            if not known:
                unknown.append(tok)
        else:
            if current is None:
                # An operand-shaped token where an instruction was expected.
                # Keep it rather than drop it, and flag it.
                current = Instruction(tok, [])
                target_stack[-1].append(current)
                forced_operands = 0
                spans.append((start, end, TAG_AOI))
                unknown.append(tok)
            else:
                if is_surplus_operand():
                    # In ASCII only an instruction can follow a complete one, so a
                    # name here is almost certainly an Add-On Instruction missing
                    # from the known set.
                    if LOGIX_NAME_SHAPE.match(tok):
                        warnings.append(
                            f"Rung {len(rungs)}: {current.mnemonic} takes "
                            f"{_operands_text(current.mnemonic)}, so {tok} after it "
                            f"was read as an instruction. If {tok} is an Add-On "
                            f"Instruction, add it to AOI_INSTRUCTIONS in converter.py "
                            f"- verify this rung."
                        )
                        current = Instruction(tok, [])
                        target_stack[-1].append(current)
                        forced_operands = 0
                        spans.append((start, end, TAG_AOI))
                        unknown.append(tok)
                        continue
                    warn_surplus(tok)
                category = _operand_category(current.mnemonic,
                                             len(current.operands), tok)
                if category:
                    spans.append((start, end, category))
                current.operands.append(tok)
                if forced_operands:
                    forced_operands -= 1

    close_rung()
    if pending:
        warnings.append(_ORPHAN_COMMENT_WARNING)
    rung_comments = _comment_list(comments, len(rungs))
    _strip_trailing_empty_rung(rungs, rung_comments)

    for r in rungs:
        _rejoin_expression_operands(r, warnings)
    warnings[:] = list(dict.fromkeys(warnings))

    if unknown:
        seen = list(dict.fromkeys(unknown))
        warnings.append(
            "Unrecognized instruction(s): " + ", ".join(seen) + " - verify output."
        )
    return rungs, warnings, spans, rung_comments


def highlight_spans(text: str, kind: str) -> list[tuple[int, int, int, int, str]]:
    """Syntax-highlight `text`, returning (line, start_col, end_col, ...) spans.

    Lines are 1-based to match Tk text indices. Works on raw pane content, so the
    input pane highlights correctly even when it has not been reformatted.
    """
    if kind == "Neutral":
        _, _, spans, _ = _parse_neutral(text)
    elif kind == "ASCII":
        _, _, spans, _ = _parse_ascii(text)
    else:
        return []

    line_starts = [0]
    for idx, ch in enumerate(text):
        if ch == "\n":
            line_starts.append(idx + 1)

    out = []
    for start, end, category in spans:
        line = bisect.bisect_right(line_starts, start) - 1
        base = line_starts[line]
        # Clamp to the end of the starting line; a span never straddles a newline
        # in practice, but a stray one must not bleed into the next rung.
        line_end = line_starts[line + 1] - 1 if line + 1 < len(line_starts) else len(text)
        out.append((line + 1, start - base, min(end, line_end) - base, category))
    return out


def _strip_trailing_empty_rung(rungs: list[list], comments: list[str | None]) -> None:
    """Studio appends the routine's END rung on a whole-routine copy. Drop at most
    one trailing empty rung; never touch a non-trailing empty rung, and never drop
    an empty rung that carries a comment."""
    if rungs and not rungs[-1] and comments[-1] is None:
        rungs.pop()
        comments.pop()


_ORPHAN_COMMENT_WARNING = ("A comment after the last rung belongs to no rung - it is "
                           "shown but not carried into a saved .shs.")


def _comment_list(comments: dict[int, list[str]], count: int) -> list[str | None]:
    """One entry per rung: the rung's comment lines joined by newlines, or None."""
    return ["\n".join(comments[k]) if k in comments else None for k in range(count)]


# ---------------------------------------------------------------------------
# Emitters
# ---------------------------------------------------------------------------
def _neutral_elements(elements: list) -> str:
    out: list[str] = []
    for el in elements:
        if isinstance(el, Instruction):
            out.append(f"{el.mnemonic}({','.join(el.operands)})")
        elif isinstance(el, Branch):
            out.append("[" + ",".join(_neutral_elements(leg) for leg in el.legs) + "]")
        elif isinstance(el, Raw):
            out.append(el.text)
    return "".join(out)


def emit_neutral_lines(rungs: list[list]) -> list[str]:
    """One string per rung, each ending in ';'. Join with '' for the Studio-safe form."""
    return [_neutral_elements(rung) + ";" for rung in rungs]


def emit_neutral(rungs: list[list]) -> str:
    return "".join(emit_neutral_lines(rungs))


def _ascii_tokens(elements: list, warnings: list[str]) -> list[str]:
    out: list[str] = []
    for el in elements:
        if isinstance(el, Instruction):
            out.append(el.mnemonic)
            for op in el.operands:
                if op == "":
                    warnings.append(
                        f"{el.mnemonic} has an empty operand, which cannot be "
                        f"represented in ASCII - it will be lost."
                    )
                    continue
                if any(ch.isspace() for ch in op):
                    # ASCII is space-delimited, so an operand containing spaces
                    # (typically a CPT/CMP/FAL/FSC expression, or a string literal)
                    # must be quoted to stay a single token. This is what Studio does.
                    if '"' in op:
                        warnings.append(
                            f"Operand {op!r} in {el.mnemonic} contains both a space "
                            f"and a double quote; it cannot be quoted unambiguously "
                            f"in ASCII - verify this rung by hand."
                        )
                    out.append('"' + op + '"')
                else:
                    out.append(op)
        elif isinstance(el, Branch):
            out.append(TOK_BST)
            for idx, leg in enumerate(el.legs):
                if idx:
                    out.append(TOK_NXB)
                out.extend(_ascii_tokens(leg, warnings))
            out.append(TOK_BND)
        elif isinstance(el, Raw):
            out.extend(el.text.split())
    return out


def emit_ascii_lines(rungs: list[list]) -> tuple[list[str], list[str]]:
    """One string per rung. Rung 0 carries no leading SOR; every rung ends with EOR."""
    warnings: list[str] = []
    lines: list[str] = []
    for idx, rung in enumerate(rungs):
        toks: list[str] = [] if idx == 0 else [TOK_SOR]
        toks.extend(_ascii_tokens(rung, warnings))
        toks.append(TOK_EOR)
        lines.append(" ".join(toks))
    return lines, list(dict.fromkeys(warnings))


def emit_ascii(rungs: list[list]) -> str:
    lines, _ = emit_ascii_lines(rungs)
    return " ".join(lines)


# ---------------------------------------------------------------------------
# Detection and the conversion pipeline
# ---------------------------------------------------------------------------
def detect(text: str) -> str | None:
    """Return 'Neutral', 'ASCII', 'Unrecognized', or None when the input is empty.

    Comment lines are ignored, so a comment mentioning SOR or BND (or holding a
    ';') never decides the format.
    """
    text = COMMENT_LINE.sub("", text)
    if not text.strip():
        return None

    # Blank out operand lists first, so a tag that happens to be spelled SOR or BND
    # inside XIC(...) does not masquerade as an ASCII keyword.
    stripped = text
    for _ in range(4):
        new = re.sub(r"\([^()]*\)", "()", stripped)
        if new == stripped:
            break
        stripped = new

    if ASCII_KEYWORD.search(stripped):
        return "ASCII"
    if ";" in text and NEUTRAL_CALL.search(text):
        return "Neutral"
    return "Unrecognized"


@dataclass
class Conversion:
    kind: str | None                  # 'Neutral' | 'ASCII' | 'Unrecognized' | None
    output: str = ""                  # single-line, newline-free, Studio-safe
    # Display: one rung per line, each rung's '//' comment lines above it.
    output_lines: list[str] = field(default_factory=list)
    input_lines: list[str] = field(default_factory=list)    # normalized input display
    input_single: str = ""            # the input format, single line, no comments
    neutral_lines: list[str] = field(default_factory=list)  # one per rung, no comments
    comments: list[str | None] = field(default_factory=list)  # one per rung
    warnings: list[str] = field(default_factory=list)
    rung_count: int = 0

    @property
    def output_kind(self) -> str:
        return {"Neutral": "ASCII", "ASCII": "Neutral"}.get(self.kind or "", "")


def convert(text: str) -> Conversion:
    kind = detect(text)
    if kind is None or kind == "Unrecognized":
        return Conversion(kind=kind)

    if kind == "Neutral":
        rungs, warnings, _, comments = _parse_neutral(text)
        out_lines, w2 = emit_ascii_lines(rungs)
        output = " ".join(out_lines)
        in_lines = neutral_lines = emit_neutral_lines(rungs)
        input_single = "".join(in_lines)
    else:
        rungs, warnings, _, comments = _parse_ascii(text)
        out_lines = neutral_lines = emit_neutral_lines(rungs)
        output = "".join(out_lines)
        in_lines, w2 = emit_ascii_lines(rungs)
        input_single = " ".join(in_lines)

    return Conversion(
        kind=kind,
        output=output,
        output_lines=_with_comments(out_lines, comments),
        input_lines=_with_comments(in_lines, comments),
        input_single=input_single,
        neutral_lines=neutral_lines,
        comments=comments,
        warnings=warnings + w2,
        rung_count=len(rungs),
    )


# ---------------------------------------------------------------------------
# Matching, shared by Find & Replace and Batch Replace
# ---------------------------------------------------------------------------
def needle_pattern(needle: str, whole_word: bool) -> str:
    """Regex source that finds `needle` literally, optionally only as a whole word."""
    pat = re.escape(needle)
    return r"(?<!\w)" + pat + r"(?!\w)" if whole_word else pat


# What batch_status reports for each column of row 0.
BATCH_BLANK = "blank"
BATCH_FOUND = "found"
BATCH_MISSING = "not found"
BATCH_DUPLICATE = "duplicate"   # same as an earlier column, which takes every match
BATCH_SHADOWED = "shadowed"     # only found inside another column's longer match


def _batch_matches(pat: re.Pattern, text: str, include_comments: bool):
    """Matches of `pat` in `text`, skipping comment lines unless included."""
    skips = ([] if include_comments
             else [m.span() for m in COMMENT_LINE.finditer(text)])
    starts = [s for s, _ in skips]
    for m in pat.finditer(text):
        k = bisect.bisect_right(starts, m.start()) - 1
        if k < 0 or m.start() >= skips[k][1]:
            yield m


def batch_replace(text: str, finds: list[str], values: list[str], *,
                  match_case: bool, whole_word: bool,
                  include_comments: bool) -> tuple[str, list[int]]:
    """Replace every column's find string with its value, all in one pass.

    Returns (new_text, counts), counts[i] being the hits of column i. Because it is
    one pass, a replacement is never replaced again, so two columns can swap names.
    Where two finds start at the same place the longest wins. Edge whitespace is
    ignored; a blank find skips the column and a blank value keeps the original.
    """
    finds = [f.strip() for f in finds]
    counts = [0] * len(finds)
    # Longest first, since a regex alternation takes the first one that fits. The
    # sort is stable, so of two identical finds the earlier column wins.
    order = sorted((i for i, f in enumerate(finds) if f),
                   key=lambda i: -len(finds[i]))
    if not order:
        return text, counts
    # One group per column, so lastindex says which one matched.
    pat = re.compile("|".join(f"({needle_pattern(finds[i], whole_word)})"
                              for i in order),
                     0 if match_case else re.IGNORECASE)
    pieces: list[str] = []
    last = 0
    for m in _batch_matches(pat, text, include_comments):
        col = order[m.lastindex - 1]
        counts[col] += 1
        value = values[col].strip() if col < len(values) else ""
        # Joined as plain strings, so backslashes and \1 stay literal.
        pieces += [text[last:m.start()], value or m.group()]
        last = m.end()
    pieces.append(text[last:])
    return "".join(pieces), counts


def batch_status(text: str, finds: list[str], *, match_case: bool,
                 whole_word: bool, include_comments: bool) -> list[str]:
    """One BATCH_* value per column of row 0, saying whether it replaces anything."""
    finds = [f.strip() for f in finds]
    _, counts = batch_replace(text, finds, [], match_case=match_case,
                              whole_word=whole_word, include_comments=include_comments)
    flags = 0 if match_case else re.IGNORECASE
    out: list[str] = []
    for i, find in enumerate(finds):
        if not find:
            out.append(BATCH_BLANK)
        # Compared by regex, so "same" means exactly what it does when matching.
        elif any(re.fullmatch(re.escape(prior), find, flags) for prior in finds[:i]):
            out.append(BATCH_DUPLICATE)
        elif counts[i]:
            out.append(BATCH_FOUND)
        else:
            alone = re.compile(needle_pattern(find, whole_word), flags)
            hit = next(_batch_matches(alone, text, include_comments), None)
            out.append(BATCH_SHADOWED if hit else BATCH_MISSING)
    return out


# ---------------------------------------------------------------------------
# Studio rung scrap files (.shs)
# ---------------------------------------------------------------------------
# Dragging rungs out of a Studio routine onto the desktop or a folder makes a file
# named "RSLogix 5000 RLL Scrap '...'.shs"; dragging such a file back into a
# routine inserts its rungs, comments included. Studio's Ctrl+C puts only plain
# text (no comments) on the clipboard, so this file is the only way comments
# travel. Not documented by Rockwell; worked out from Studio's own files and
# confirmed by dragging rebuilt files back into Studio (README, Sources).
#
# Layout:
#   * A header: an MFC class tag for "CScrapFileHeader", then a length-prefixed
#     UTF-16 label, "rung" when the file holds one rung and "rungs" otherwise
#     (seen in Studio's files for 1 and 3 rungs).
#   * UTF-16LE text, one entry per LF: "RG: <neutral text>;" is a rung and
#     "RC: <comment>" is the comment of the rung just before it. Line breaks
#     inside a comment are CR LF. There are no counts, lengths or checksums.
#   * Studio writes the whole file in C text mode, so every 0x0A *byte* is stored
#     as 0x0D 0x0A. Reading undoes that and writing redoes it.
SHS_CLASS = b"\xff\xff\x00\x00\x10\x00CScrapFileHeader"
SHS_ENTRY_SPLIT = re.compile(r"(?<!\r)\n")     # an LF that is not part of a CR LF


def _shs_header(label: str) -> bytes:
    return (SHS_CLASS + b"\x01\x00\x00\x00\xff\xfe\xff" + bytes([len(label)])
            + label.encode("utf-16-le"))


SHS_HEADERS = (_shs_header("rungs"), _shs_header("rung"))


def is_shs(data: bytes) -> bool:
    return data.startswith(SHS_CLASS)


def read_shs(data: bytes) -> tuple[list[str], list[str | None], list[str]]:
    """Read a Studio rung scrap file into (neutral rung lines, comments, warnings).

    comments[k] is rung k's comment with '\\n' line breaks, or None.
    """
    raw = data.replace(b"\r\n", b"\n")
    if not raw.startswith(SHS_CLASS):
        raise ConversionError("This is not a Studio rung scrap (.shs) file.")
    header = next((h for h in SHS_HEADERS if raw.startswith(h)), None)
    if header is None:
        raise ConversionError("This Studio scrap file does not hold ladder rungs, or "
                              "uses a layout this tool has not seen before.")
    try:
        body = raw[len(header):].decode("utf-16-le")
    except UnicodeDecodeError as exc:
        raise ConversionError(f"The scrap file's text could not be read: {exc}") from exc

    rungs: list[str] = []
    comments: list[str | None] = []
    warnings: list[str] = []
    for entry in SHS_ENTRY_SPLIT.split(body):
        if not entry:
            continue
        tag, _, value = entry.partition(": ")
        if tag == "RG":
            rungs.append(value)
            comments.append(None)
        elif tag == "RC":
            text = value.replace("\r\n", "\n")
            if not rungs:
                warnings.append("The scrap file has a comment before its first rung "
                                "- ignored.")
            elif comments[-1] is None:
                comments[-1] = text
            else:
                comments[-1] += "\n" + text
        else:
            warnings.append(f"Unrecognized entry in the scrap file ignored: {entry[:40]!r}")
    if not rungs:
        raise ConversionError("The scrap file contains no rungs.")
    return rungs, comments, warnings


def shs_pane_text(data: bytes) -> tuple[str, list[str]]:
    """A scrap file as pane text: each rung on its own line, its comment above it."""
    rungs, comments, warnings = read_shs(data)
    return "\n".join(_with_comments(rungs, comments)), warnings


def build_shs(neutral_lines: list[str], comments: list[str | None]) -> bytes:
    """Write rungs and their comments as a Studio rung scrap file."""
    parts: list[str] = []
    for number, (line, comment) in enumerate(zip(neutral_lines, comments)):
        if "\n" in line or "\r" in line:
            raise ConversionError(f"Rung {number} has a line break inside an operand, "
                                  f"which a scrap file cannot hold. Remove it and retry.")
        parts.append(f"RG: {line}\n")
        if comment is not None:
            parts.append("RC: " + comment.replace("\n", "\r\n") + "\n")
    header = _shs_header("rung" if len(neutral_lines) == 1 else "rungs")
    return (header + "".join(parts).encode("utf-16-le")).replace(b"\n", b"\r\n")


def neutral_to_ascii(text: str) -> str:
    rungs, _ = parse_neutral(text)
    return emit_ascii(rungs)


def ascii_to_neutral(text: str) -> str:
    rungs, _ = parse_ascii(text)
    return emit_neutral(rungs)


# ---------------------------------------------------------------------------
# Self-test fixtures
# ---------------------------------------------------------------------------
# The canonical pair is a real Studio copy of a safety routine, in both formats,
# with the tag names changed. Structure, spacing and instruction order are as
# Studio produced them.
CANON_NEUTRAL = (
    "NOP();"
    "[XIC(SafetyZone[2].ZoneSafe)XIC(SafetyZone[2].QuickStopOK)"
    "XIC(SafetyZone[2].SafeStopOK),XIC(SafetyZone[2].GatesClosed)"
    "XIC(SafetyZone[2].EStopsOK)XIC(SafetyZone[2].FeedbackOK)]"
    "NOP();"
    "[XIC(HMI_SafetyFaultReset_PB),XIC(Cell_DataFromLinePLC.ResetPB)]"
    "OTE(SafetyZone[2].ResetCmd);"
    "XIO(SafetyZone[2].ResetLock)XIC(SafetyZone[2].ResetCmd)"
    "XIC(SafetyZone[2].FeedbackOK)OSF(SafetyZone[2].Edge.1,"
    "SafetyZone[2].ResetFallingEdge);"
    "[XIO(SafetyZone[2].QuickStopOK)ONS(SafetyZone[2].Edge.0)"
    "OTL(SafetyZone[2].ResetLock),XIO(SafetyZone[2].SafeStopOK)"
    "OTU(SafetyZone[2].ResetLock)];"
    "XIC(EStopPB[1].DCS.O1)XIC(EStopPB[2].DCS.O1)XIC(EStopPB[3].DCS.O1)"
    "XIC(EStopPB[4].DCS.O1)XIC(EStopPB[5].DCS.O1)XIC(EStopPB[6].DCS.O1)"
    "OTE(SafetyZone[2].EStopsOK);"
    "OTE(SafetyZone[2].GatesClosed);"
    "OTE(SafetyZone[2].PullCordsOK);"
    "OTE(SafetyZone[2].DrivesSafe);"
    "XIC(Cell_DataFromLinePLC.SafetyPermissive)XIC(SafetyZone[2].EStopsOK)"
    "XIC(SafetyZone[2].GatesClosed)XIC(SafetyZone[2].PullCordsOK)"
    "XIC(SafetyZone[2].DrivesSafe)OTE(SafetyZone[2].ZoneSafe);"
)

CANON_ASCII = (
    "NOP EOR "
    "SOR BST XIC SafetyZone[2].ZoneSafe XIC SafetyZone[2].QuickStopOK "
    "XIC SafetyZone[2].SafeStopOK NXB XIC SafetyZone[2].GatesClosed "
    "XIC SafetyZone[2].EStopsOK XIC SafetyZone[2].FeedbackOK BND "
    "NOP EOR "
    "SOR BST XIC HMI_SafetyFaultReset_PB NXB XIC Cell_DataFromLinePLC.ResetPB BND "
    "OTE SafetyZone[2].ResetCmd EOR "
    "SOR XIO SafetyZone[2].ResetLock XIC SafetyZone[2].ResetCmd "
    "XIC SafetyZone[2].FeedbackOK OSF SafetyZone[2].Edge.1 "
    "SafetyZone[2].ResetFallingEdge EOR "
    "SOR BST XIO SafetyZone[2].QuickStopOK ONS SafetyZone[2].Edge.0 "
    "OTL SafetyZone[2].ResetLock NXB XIO SafetyZone[2].SafeStopOK "
    "OTU SafetyZone[2].ResetLock BND EOR "
    "SOR XIC EStopPB[1].DCS.O1 XIC EStopPB[2].DCS.O1 XIC EStopPB[3].DCS.O1 "
    "XIC EStopPB[4].DCS.O1 XIC EStopPB[5].DCS.O1 XIC EStopPB[6].DCS.O1 "
    "OTE SafetyZone[2].EStopsOK EOR "
    "SOR OTE SafetyZone[2].GatesClosed EOR "
    "SOR OTE SafetyZone[2].PullCordsOK EOR "
    "SOR OTE SafetyZone[2].DrivesSafe EOR "
    "SOR XIC Cell_DataFromLinePLC.SafetyPermissive XIC SafetyZone[2].EStopsOK "
    "XIC SafetyZone[2].GatesClosed XIC SafetyZone[2].PullCordsOK "
    "XIC SafetyZone[2].DrivesSafe OTE SafetyZone[2].ZoneSafe EOR"
)

# Nested branches -- the sample above has none, so this pair is our own fixture.
NESTED_NEUTRAL = (
    "[XIC(Start_PB)[XIC(Mode.Auto),XIC(Mode.Manual)XIC(Enable_SW)]XIC(Guard_Closed),"
    "XIC(Bypass_KeySw)]OTE(Motor_Run);"
    "[[XIC(a),XIC(b)],XIC(c)]OTE(d);"
)
NESTED_ASCII = (
    "BST XIC Start_PB BST XIC Mode.Auto NXB XIC Mode.Manual XIC Enable_SW BND "
    "XIC Guard_Closed NXB XIC Bypass_KeySw BND OTE Motor_Run EOR "
    "SOR BST BST XIC a NXB XIC b BND NXB XIC c BND OTE d EOR"
)

# Expression operands containing spaces. Adapted from a real drive routine with the
# tag names changed; the expected ASCII form (quoted expression) was confirmed
# against Studio.
EXPR_NEUTRAL = (
    "CPT(Drive1.Status.Current,_Drive1:I.OutputCurrent / "
    "(Drive1.Config.MotorFLA *100));"
    "CPT(Drive1.Status.Torque,_Drive1:I.TorqueCurrent / "
    "(Drive1.Config.MotorFLA*100));"
)
EXPR_ASCII = (
    'CPT Drive1.Status.Current "_Drive1:I.OutputCurrent / '
    '(Drive1.Config.MotorFLA *100)" EOR '
    'SOR CPT Drive1.Status.Torque "_Drive1:I.TorqueCurrent / '
    '(Drive1.Config.MotorFLA*100)" EOR'
)

# The other three expression-taking instructions behave identically.
EXPR2_NEUTRAL = (
    "CMP(Speed_A > Speed_B)OTE(Fast);"
    "FAL(Ctl,10,0,ALL,Dst[0],Src[0] + 5);"
    "FSC(Ctl2,10,0,INC,Src[0] >= Limit);"
)
EXPR2_ASCII = (
    'CMP "Speed_A > Speed_B" OTE Fast EOR '
    'SOR FAL Ctl 10 0 ALL Dst[0] "Src[0] + 5" EOR '
    'SOR FSC Ctl2 10 0 INC "Src[0] >= Limit" EOR'
)

# A rung scrap (.shs) laid out exactly as Studio writes one -- invented tags and
# comments, but the structure of a real file: rung 0 uncommented, a NOP() header
# rung with a 4-line banner, and a 1-line comment ending in a line break, which
# Studio keeps. Entries end in LF, comment lines in CR LF, and the final
# .replace() is Studio's text-mode write turning each 0x0A byte into 0x0D 0x0A.
SHS_FIXTURE_TEXT = (
    "RG: [XIC(Gate[1].Unlocked),XIC(Gate[1].Fault)]OTE(Gate[1].Lamp);\n"
    "RG: NOP();\n"
    "RC: ********\r\nAREA 1 SAFETY GATE\r\nGATE 1\r\n********\n"
    "RG: XIC(Gate[1].ResetPB)ONS(Gate[1].Edge.0)OTE(Gate[1].ResetCmd);\n"
    "RC: RESET ON THE FALLING EDGE.\r\n\n"
)
SHS_FIXTURE = (b"\xff\xff\x00\x00\x10\x00CScrapFileHeader\x01\x00\x00\x00\xff\xfe\xff\x05"
               + "rungs".encode("utf-16-le")
               + SHS_FIXTURE_TEXT.encode("utf-16-le")).replace(b"\n", b"\r\n")
SHS_FIXTURE_COMMENTS = [None, "********\nAREA 1 SAFETY GATE\nGATE 1\n********",
                        "RESET ON THE FALLING EDGE.\n"]
# Studio labels a one-rung scrap "rung" instead of "rungs" (invented tags again).
SHS_ONE_RUNG = (b"\xff\xff\x00\x00\x10\x00CScrapFileHeader\x01\x00\x00\x00\xff\xfe\xff\x04"
                + "rung".encode("utf-16-le")
                + "RG: XIC(Conveyor[2].Ready)OTE(Conveyor[2].Run);\nRC: START CONVEYOR 2\n"
                .encode("utf-16-le")).replace(b"\n", b"\r\n")

# A mid-routine empty rung must survive; exactly one trailing empty rung is dropped.
EMPTY_NEUTRAL = "XIC(a)OTE(b);;XIC(c)OTE(d);"
EMPTY_ASCII = "XIC a OTE b EOR SOR EOR SOR XIC c OTE d EOR"


def _noisy_ascii() -> str:
    """The canonical ASCII with real hand/Studio noise applied."""
    noisy = CANON_ASCII
    # The Estop-string rung loses its EOR and runs straight into the next SOR.
    noisy = noisy.replace(
        "OTE SafetyZone[2].EStopsOK EOR SOR OTE SafetyZone[2].GatesClosed",
        "OTE SafetyZone[2].EStopsOK SOR OTE SafetyZone[2].GatesClosed",
    )
    # Stray double spaces before some EORs.
    noisy = noisy.replace("].ResetCmd EOR", "].ResetCmd  EOR")
    noisy = noisy.replace("].PullCordsOK EOR", "].PullCordsOK   EOR")
    return noisy


def _diff(label: str, got: str, want: str) -> str:
    for idx, (a, b) in enumerate(zip(got, want)):
        if a != b:
            lo = max(0, idx - 45)
            return (
                f"{label}: first difference at char {idx}\n"
                f"  got : ...{got[lo:idx + 45]}\n"
                f"  want: ...{want[lo:idx + 45]}"
            )
    if len(got) != len(want):
        if len(got) > len(want):
            return f"{label}: output is longer by {len(got) - len(want)} chars\n  extra: {got[len(want):][:90]!r}"
        return f"{label}: output is shorter by {len(want) - len(got)} chars\n  missing: {want[len(got):][:90]!r}"
    return f"{label}: mismatch"


def selftest(verbose: bool = True) -> tuple[int, int, list[str]]:
    failures: list[str] = []
    checks: list[tuple[str, str, str]] = []   # (label, got, want)

    # 1. Direct conversion in each direction equals the paired canonical form.
    checks.append(("Neutral -> ASCII (canonical)", neutral_to_ascii(CANON_NEUTRAL), CANON_ASCII))
    checks.append(("ASCII -> Neutral (canonical)", ascii_to_neutral(CANON_ASCII), CANON_NEUTRAL))

    # 2. Lossless round-trips.
    checks.append((
        "Round-trip Neutral -> ASCII -> Neutral",
        ascii_to_neutral(neutral_to_ascii(CANON_NEUTRAL)), CANON_NEUTRAL,
    ))
    checks.append((
        "Round-trip ASCII -> Neutral -> ASCII",
        neutral_to_ascii(ascii_to_neutral(CANON_ASCII)), CANON_ASCII,
    ))

    # 3. Nested branches, both directions and both round-trips.
    checks.append(("Nested Neutral -> ASCII", neutral_to_ascii(NESTED_NEUTRAL), NESTED_ASCII))
    checks.append(("Nested ASCII -> Neutral", ascii_to_neutral(NESTED_ASCII), NESTED_NEUTRAL))
    checks.append((
        "Nested round-trip Neutral -> ASCII -> Neutral",
        ascii_to_neutral(neutral_to_ascii(NESTED_NEUTRAL)), NESTED_NEUTRAL,
    ))

    # 4. Noisy input normalizes to the canonical single-line output.
    checks.append(("Noisy ASCII normalizes", neutral_to_ascii(ascii_to_neutral(_noisy_ascii())), CANON_ASCII))
    checks.append(("Noisy ASCII -> Neutral", ascii_to_neutral(_noisy_ascii()), CANON_NEUTRAL))

    # 5. Newlines between rungs are insignificant on input and never emitted.
    nl_ascii = CANON_ASCII.replace(" SOR ", "\nSOR ")
    checks.append(("Newline-separated ASCII -> Neutral", ascii_to_neutral(nl_ascii), CANON_NEUTRAL))
    nl_neutral = CANON_NEUTRAL.replace(";", ";\n")
    checks.append(("Newline-separated Neutral -> ASCII", neutral_to_ascii(nl_neutral), CANON_ASCII))

    # 6. Raw Studio copy: spaces between rungs plus a trailing empty END rung.
    raw_studio = CANON_NEUTRAL.replace(";", ";   ") + ";"
    checks.append(("Raw Studio neutral (spaces + END rung)", neutral_to_ascii(raw_studio), CANON_ASCII))

    # 7. Empty rungs: mid-routine preserved, one trailing dropped.
    checks.append(("Empty rung Neutral -> ASCII", neutral_to_ascii(EMPTY_NEUTRAL), EMPTY_ASCII))
    checks.append(("Empty rung ASCII -> Neutral", ascii_to_neutral(EMPTY_ASCII), EMPTY_NEUTRAL))
    checks.append((
        "Only one trailing empty rung is stripped",
        neutral_to_ascii("XIC(a);;;"), "XIC a EOR SOR EOR",
    ))

    # 8. Bracket/paren/comma disambiguation inside operands.
    tricky = "MOV(Array[1,2],Dest[3].Sub)EQU(Tag[Idx[0]],7)CPT(Dest,(A+B)*C);"
    checks.append(("Operand brackets/commas survive Neutral -> ASCII",
                   neutral_to_ascii(tricky),
                   "MOV Array[1,2] Dest[3].Sub EQU Tag[Idx[0]] 7 CPT Dest (A+B)*C EOR"))
    checks.append(("Operand brackets/commas round-trip", ascii_to_neutral(neutral_to_ascii(tricky)), tricky))

    # 9. Expression operands with spaces are quoted in ASCII, both directions.
    checks.append(("CPT expression Neutral -> ASCII", neutral_to_ascii(EXPR_NEUTRAL), EXPR_ASCII))
    checks.append(("CPT expression ASCII -> Neutral", ascii_to_neutral(EXPR_ASCII), EXPR_NEUTRAL))
    checks.append(("CPT expression round-trip",
                   ascii_to_neutral(neutral_to_ascii(EXPR_NEUTRAL)), EXPR_NEUTRAL))
    checks.append(("CMP/FAL/FSC expressions Neutral -> ASCII",
                   neutral_to_ascii(EXPR2_NEUTRAL), EXPR2_ASCII))
    checks.append(("CMP/FAL/FSC expressions ASCII -> Neutral",
                   ascii_to_neutral(EXPR2_ASCII), EXPR2_NEUTRAL))

    # An expression that arrives UNQUOTED (hand-written, or from an older build)
    # is re-assembled rather than shattered into separate operands.
    checks.append((
        "Unquoted CPT expression is recovered",
        ascii_to_neutral(EXPR_ASCII.replace('"', "")), EXPR_NEUTRAL,
    ))
    checks.append((
        "Unquoted CMP/FAL/FSC expressions are recovered",
        ascii_to_neutral(EXPR2_ASCII.replace('"', "")), EXPR2_NEUTRAL,
    ))

    # A quoted operand is never mistaken for a mnemonic.
    checks.append((
        "Quoted operand is not classified as a mnemonic",
        ascii_to_neutral('CPT Dest "MOV + XIC"'), 'CPT(Dest,MOV + XIC);',
    ))

    # A string literal containing spaces now survives the trip through ASCII.
    checks.append((
        "String literal with spaces round-trips",
        ascii_to_neutral(neutral_to_ascii("MOV('hello world',Dest);")),
        "MOV('hello world',Dest);",
    ))

    # 9b. Zero-operand instructions.
    checks.append(("Zero-operand instructions", neutral_to_ascii("NOP()AFI()TND();"), "NOP AFI TND EOR"))

    # 10. RM014's own branch form, which uses a leading comma (empty first leg).
    #     1756-RM014E-EN-P p.211: N: XIC(conveyor_a)[,XIC(input_1) XIO(input_2) ]OTE(light_1);
    rm014 = "XIC(conveyor_a)[,XIC(input_1) XIO(input_2) ]OTE(light_1);"
    checks.append((
        "RM014 leading-comma branch (empty first leg)",
        neutral_to_ascii(rm014),
        "XIC conveyor_a BST NXB XIC input_1 XIO input_2 BND OTE light_1 EOR",
    ))
    checks.append((
        "RM014 leading-comma branch round-trips",
        ascii_to_neutral(neutral_to_ascii(rm014)),
        "XIC(conveyor_a)[,XIC(input_1)XIO(input_2)]OTE(light_1);",
    ))

    # 11. Emitted output must never contain a newline.
    for label, produced in (
        ("ASCII output", neutral_to_ascii(CANON_NEUTRAL)),
        ("Neutral output", ascii_to_neutral(CANON_ASCII)),
    ):
        if "\n" in produced or "\r" in produced:
            failures.append(f"{label} contains a newline character")

    # 11b. Syntax highlighting spans land on exactly the right substrings.
    def _tagged(sample: str, kind: str) -> list[tuple[str, str]]:
        lines = sample.split("\n")
        return [(lines[ln - 1][a:b], cat)
                for ln, a, b, cat in highlight_spans(sample, kind)]

    hl_ascii = ('SOR BST XIC Tank_Enable NXB Example_Aoi_1 Tag_A BND '
                'TON T1 5000 0 CPT D "A / (B *100)" EOR')
    checks.append((
        "Highlight spans, ASCII",
        repr(_tagged(hl_ascii, "ASCII")),
        repr([("SOR", "rung"), ("BST", "branch"), ("XIC", "instruction"),
              ("NXB", "branch"), ("Example_Aoi_1", "aoi"), ("BND", "branch"),
              ("TON", "instruction"), ("5000", "literal"), ("0", "literal"),
              ("CPT", "instruction"), ('"A / (B *100)"', "expression"),
              ("EOR", "rung")]),
    ))

    hl_neutral = "[XIC(Tank_Enable),Example_Aoi_1(Tag_A)]TON(T1,5000,0)CPT(D,A / (B *100));"
    checks.append((
        "Highlight spans, Neutral",
        repr(_tagged(hl_neutral, "Neutral")),
        repr([("[", "branch"), ("XIC", "instruction"), (",", "branch"),
              ("Example_Aoi_1", "aoi"), ("]", "branch"), ("TON", "instruction"),
              ("5000", "literal"), ("0", "literal"), ("CPT", "instruction"),
              ("A / (B *100)", "expression"), (";", "rung")]),
    ))

    # Spans must stay inside their own display line when rungs are one per line.
    multi = "XIC a OTE b EOR\nSOR XIC c OTE d EOR"
    for ln, a, b, _cat in highlight_spans(multi, "ASCII"):
        if b > len(multi.split("\n")[ln - 1]):
            failures.append(f"highlight span {(ln, a, b)} runs past the end of its line")

    # Radix and string literals count as raw values; tags never do.
    for token, want_literal in (("5000", True), ("16#000F", True), ("2#0000_1111", True),
                                ("-12.5", True), ("'text'", True),
                                ("Tank_Enable", False), ("Zone[2].Bit", False),
                                ("_Drive1:I.Data", False), ("ALL", False)):
        if _is_literal(token) != want_literal:
            failures.append(f"_is_literal({token!r}) should be {want_literal}")

    # 11c. Logix v36 renamed 16 mnemonics; both spellings must be recognized.
    checks.append((
        "v36 mnemonics ASCII -> Neutral",
        ascii_to_neutral(
            "EQ Speed_A Speed_B MOVE Src Dst EOR "
            "SOR LIMIT Lo_Lim Test Hi_Lim GT A_Val B_Val EOR "
            "SOR TRUNC In_Val Out_Val TO_BCD Raw_Val Bcd_Val EOR "
            "SOR ACOS X_Val Y_Val SQRT S_Val R_Val EXPT P_Val Q_Val EOR"
        ),
        "EQ(Speed_A,Speed_B)MOVE(Src,Dst);"
        "LIMIT(Lo_Lim,Test,Hi_Lim)GT(A_Val,B_Val);"
        "TRUNC(In_Val,Out_Val)TO_BCD(Raw_Val,Bcd_Val);"
        "ACOS(X_Val,Y_Val)SQRT(S_Val,R_Val)EXPT(P_Val,Q_Val);",
    ))
    checks.append((
        "Legacy mnemonics still work alongside them",
        ascii_to_neutral("EQU A B MOV S D EOR SOR LIM L T H GRT X Y EOR"),
        "EQU(A,B)MOV(S,D);LIM(L,T,H)GRT(X,Y);",
    ))

    for legacy, current in V36_MNEMONIC_UPDATES.items():
        for mnemonic in (legacy, current):
            if mnemonic not in INSTRUCTION_SET:
                failures.append(f"{mnemonic} missing from the known instruction set")
            if not classify_token(mnemonic):
                failures.append(f"{mnemonic} is not classified as a mnemonic")

    # These four are the dangerous ones: too long, or containing '_', so the shape
    # heuristic alone reads them as operands and silently folds them into the
    # preceding instruction.
    for mnemonic in ("LIMIT", "TRUNC", "TO_BCD", "BCD_TO"):
        if MNEMONIC_SHAPE.match(mnemonic):
            failures.append(f"{mnemonic} unexpectedly matches the shape heuristic")
        got = ascii_to_neutral(f"XIC Enable_Bit {mnemonic} A_Val B_Val EOR")
        want = f"XIC(Enable_Bit){mnemonic}(A_Val,B_Val);"
        if got != want:
            failures.append(f"{mnemonic} was folded into the previous instruction: {got}")

    # None of the v36 spellings may raise the unrecognized-instruction warning.
    _, v36_warnings = parse_ascii(
        "EQ A B GT C D GE E F LE G H LT I J NE K L MOVE M N LIMIT O P Q "
        "TRUNC R S SQRT T U EXPT V W ACOS X Y ASIN Z A1 ATAN B1 C1 "
        "TO_BCD D1 E1 BCD_TO F1 G1 EOR"
    )
    if any("Unrecognized instruction" in w for w in v36_warnings):
        failures.append(f"v36 mnemonics were flagged as unrecognized: {v36_warnings}")

    # 11d. Branch nesting is capped, and refused cleanly rather than crashing.
    deep_neutral = "[" * (MAX_BRANCH_DEPTH + 5) + "XIC(a)" + "]" * (MAX_BRANCH_DEPTH + 5) + ";"
    deep_ascii = "BST " * (MAX_BRANCH_DEPTH + 5) + "XIC a " + "BND " * (MAX_BRANCH_DEPTH + 5) + "EOR"
    for label, sample, kind in (("Neutral", deep_neutral, "Neutral"),
                                ("ASCII", deep_ascii, "ASCII")):
        try:
            convert(sample)
            failures.append(f"over-deep {label} nesting was accepted instead of refused")
        except ConversionError:
            pass
        except RecursionError:
            failures.append(f"over-deep {label} nesting still raises RecursionError")
        # highlight_spans walks the same parsers, so it must refuse identically
        try:
            highlight_spans(sample, kind)
            failures.append(f"highlight_spans accepted over-deep {label} nesting")
        except ConversionError:
            pass
        except RecursionError:
            failures.append(f"highlight_spans still raises RecursionError on {label}")

    # A pile of unclosed brackets is the realistic trigger: a mis-picked file.
    try:
        convert("[" * 5000 + "XIC(a);")
        failures.append("5000 unclosed '[' was accepted instead of refused")
    except ConversionError:
        pass
    except RecursionError:
        failures.append("5000 unclosed '[' still raises RecursionError")

    # Just under the cap must still convert normally, both directions.
    ok_depth = MAX_BRANCH_DEPTH - 1
    ok_neutral = "[" * ok_depth + "XIC(a)" + "]" * ok_depth + ";"
    try:
        round_tripped = ascii_to_neutral(neutral_to_ascii(ok_neutral))
        if round_tripped != ok_neutral:
            failures.append(f"nesting at depth {ok_depth} did not round-trip")
    except Exception as exc:                                   # noqa: BLE001
        failures.append(f"nesting at depth {ok_depth} should convert, raised {exc!r}")

    # 12. Format detection.
    for text, want in (
        (CANON_NEUTRAL, "Neutral"),
        (CANON_ASCII, "ASCII"),
        ("", None),
        ("   ", None),
        ("hello world", "Unrecognized"),
        ("XIC(SOR)OTE(BND);", "Neutral"),      # keyword-shaped tags inside operands
    ):
        got = detect(text)
        if got != want:
            failures.append(f"detect({text[:32]!r}) returned {got!r}, expected {want!r}")

    # 12b. Rung comments and Studio rung scrap (.shs) files.
    if b"\x0d\x00\x0d\x0a\x00" not in SHS_FIXTURE:
        failures.append("SHS fixture lost Studio's text-mode CR LF expansion")
    shs_rungs, shs_comments, shs_warn = read_shs(SHS_FIXTURE)
    checks.append(("Scrap file: rungs read",
                   repr(shs_rungs),
                   repr(["[XIC(Gate[1].Unlocked),XIC(Gate[1].Fault)]OTE(Gate[1].Lamp);",
                         "NOP();",
                         "XIC(Gate[1].ResetPB)ONS(Gate[1].Edge.0)OTE(Gate[1].ResetCmd);"])))
    checks.append(("Scrap file: each comment goes to the rung before it",
                   repr(shs_comments), repr(SHS_FIXTURE_COMMENTS)))
    checks.append(("Scrap file rebuilds byte for byte",
                   build_shs(shs_rungs, shs_comments).hex(), SHS_FIXTURE.hex()))
    one_rungs, one_comments, _ = read_shs(SHS_ONE_RUNG)
    checks.append(("One-rung scrap file (labelled 'rung') is read",
                   repr((one_rungs, one_comments)),
                   repr((["XIC(Conveyor[2].Ready)OTE(Conveyor[2].Run);"], ["START CONVEYOR 2"]))))
    checks.append(("One-rung scrap file rebuilds byte for byte",
                   build_shs(one_rungs, one_comments).hex(), SHS_ONE_RUNG.hex()))
    # A dropped file list, ANSI as Studio sends it and UTF-16 as Explorer does.
    hdrop_header = (20).to_bytes(4, "little") + bytes(12)
    checks.append(("Dropped file lists are read (ANSI and Unicode)",
                   repr([parse_hdrop(hdrop_header + bytes(4) + b"C:\\T\\a.shs\0C:\\b.txt\0\0"),
                         parse_hdrop(hdrop_header + (1).to_bytes(4, "little")
                                     + "C:\\T\\Gr\u00fc\u00dfe.shs\0\0".encode("utf-16-le"))]),
                   repr([["C:\\T\\a.shs", "C:\\b.txt"], ["C:\\T\\Gr\u00fc\u00dfe.shs"]])))
    pane_text, _ = shs_pane_text(SHS_FIXTURE)
    checks.append(("Scrap file shows comments above their rung",
                   pane_text,
                   "[XIC(Gate[1].Unlocked),XIC(Gate[1].Fault)]OTE(Gate[1].Lamp);\n"
                   "// ********\n// AREA 1 SAFETY GATE\n// GATE 1\n// ********\n"
                   "NOP();\n"
                   "// RESET ON THE FALLING EDGE.\n//\n"
                   "XIC(Gate[1].ResetPB)ONS(Gate[1].Edge.0)OTE(Gate[1].ResetCmd);"))
    via_pane = convert(pane_text)
    checks.append(("Scrap -> pane -> scrap is byte for byte",
                   build_shs(via_pane.neutral_lines, via_pane.comments).hex(),
                   SHS_FIXTURE.hex()))
    via_ascii = convert("\n".join(via_pane.output_lines))
    checks.append(("Comments survive the ASCII side and back",
                   build_shs(via_ascii.neutral_lines, via_ascii.comments).hex(),
                   SHS_FIXTURE.hex()))
    for label, single in (("ASCII output", via_pane.output),
                          ("single-line input", via_pane.input_single)):
        if "//" in single or "AREA" in single or "\n" in single:
            failures.append(f"comment text leaked into the {label}: {single[:60]!r}")
    checks.append((
        "A comment belongs to the next rung, even after a missing EOR",
        repr(convert("XIC a OTE b\n// note\nSOR XIC c OTE d EOR").comments),
        repr([None, "note"]),
    ))
    checks.append((
        "'//' after logic on the same line is not a comment",
        repr([c for c in convert("XIC(a)OTE(b);\n  // indented is fine\n"
                                 "XIC(c)OTE(d); // not this").comments if c]),
        repr(["indented is fine"]),
    ))
    checks.append((
        "A commented empty last rung is kept",
        repr(convert("XIC(a);\n// spare\n;").comments), repr([None, "spare"]),
    ))
    if detect("// SOR BND ; EOR\nXIC(a)OTE(b);") != "Neutral":
        failures.append("a comment mentioning ASCII keywords changed the detected format")
    if detect("// only a comment") is not None:
        failures.append("comment-only input should count as empty")
    if not any("belongs to no rung" in w for w in convert("XIC(a);\n// orphan").warnings):
        failures.append("a comment after the last rung raised no warning")
    if ("comment" not in [cat for *_, cat in highlight_spans("// hi\nXIC(a);", "Neutral")]
            or "comment" not in [cat for *_, cat in highlight_spans("// hi\nXIC a EOR", "ASCII")]):
        failures.append("comment lines are not highlighted as comments")
    for label, bad in (("not a scrap", b"hello"),
                       ("not rungs", SHS_CLASS + b"\x01\x00\x00\x00\xff\xfe\xff\x04"
                                     + "tags".encode("utf-16-le"))):
        try:
            read_shs(bad)
            failures.append(f"read_shs accepted a file that is {label}")
        except ConversionError:
            pass
    try:
        build_shs(["CPT(d,a +\nb);"], [None])
        failures.append("build_shs wrote a rung containing a line break")
    except ConversionError:
        pass

    # 13. Unrecognized mnemonics warn but are never dropped.
    rungs, warns = parse_ascii("SOR EXAMPLE_AOI Tag_A XYZQ Tag_B EOR")
    emitted = emit_neutral(rungs)
    if "EXAMPLE_AOI" not in emitted or "XYZQ" not in emitted or "Tag_B" not in emitted:
        failures.append(f"AOI tokens were dropped: {emitted}")
    if not any("Unrecognized instruction" in w for w in warns):
        failures.append(f"expected an unrecognized-instruction warning, got {warns}")

    # 13b. A tag-shaped AOI after a fixed-operand instruction is not folded into
    #      it silently (bug found 2026-12-01: XIC(Motor_On,Example_Aoi_1,...)).
    surplus_in = "XIC Tag_A OTE Tag_B EOR SOR XIC Motor_On Example_Aoi_1 Tag_A Tag_B EOR"
    surplus = convert(surplus_in)
    checks.append(("Tag-shaped AOI after XIC in a later rung is split off",
                   surplus.output, "XIC(Tag_A)OTE(Tag_B);XIC(Motor_On)Example_Aoi_1(Tag_A,Tag_B);"))
    if not any(w.startswith("Rung 1: XIC takes 1 operand") and "Example_Aoi_1" in w
               and "AOI_INSTRUCTIONS" in w for w in surplus.warnings):
        failures.append(f"split-off AOI raised no warning naming rung 1: {surplus.warnings}")
    if not any("Unrecognized instruction(s): Example_Aoi_1" in w for w in surplus.warnings):
        failures.append(f"split-off AOI missing from the unrecognized list: {surplus.warnings}")
    if ("Example_Aoi_1", "aoi") not in _tagged(surplus_in, "ASCII"):
        failures.append("split-off AOI is not highlighted as an AOI")
    for mnemonic in ("XIC", "XIO", "OTE", "OTL", "OTU", "ONS", "TON", "MOV", "NOP"):
        ops = [f"Op_{i}" for i in range(FIXED_OPERAND_COUNT.get(mnemonic, 0))]
        checks.append((f"Tag-shaped AOI after {mnemonic} is split off",
                       ascii_to_neutral(" ".join([mnemonic, *ops, "Example_Aoi_1 Tag_B EOR"])),
                       f"{mnemonic}({','.join(ops)})Example_Aoi_1(Tag_B);"))
    # Every entry: a full operand list raises nothing; one name more is split off.
    for mnemonic, count in FIXED_OPERAND_COUNT.items():
        ops = [f"Op_{i}" for i in range(count)]
        full = convert(" ".join([mnemonic, *ops, "OTE Tag_B EOR"]))
        if full.output != f"{mnemonic}({','.join(ops)})OTE(Tag_B);" or full.warnings:
            failures.append(f"{mnemonic} with its {count} operand(s) misread: "
                            f"{full.output} {full.warnings}")
        if (ascii_to_neutral(" ".join([mnemonic, *ops, "Example_Aoi_1 Tag_B EOR"]))
                != f"{mnemonic}({','.join(ops)})Example_Aoi_1(Tag_B);"):
            failures.append(f"a tag-shaped AOI after {mnemonic} was not split off")
    if len(FIXED_OPERAND_COUNT) != 192 or not set(FIXED_OPERAND_COUNT) <= set(KNOWN_INSTRUCTIONS):
        failures.append(f"FIXED_OPERAND_COUNT should hold 192 RM014E instructions, "
                        f"has {len(FIXED_OPERAND_COUNT)}")
    # The checks above take their counts from the table, so they can't catch a
    # wrong count. These can't be satisfied by editing the table alone.
    # Formats copied from 1756-RM014E-EN-P pp. 211-222:
    for fmt in ("XIC(data_bit)", "ONS(storage_bit)", "OSR(storage_bit,output_bit)",
                "MOV(source,destination)", "TON(timer,preset,accum)",
                "CTU(counter,preset,accum)", "RES(structure)", "AFI()",
                "GSV(class_name,instance_name,attribute_name,destination)",
                "FFL(source,FIFO,control,length,position)",
                "PID(PID,process_variable,tieback,control_variable,pid_master_loop,"
                "inhold_bit,inhold_value)"):
        mnemonic, args = fmt[:-1].split("(")
        want = len(args.split(",")) if args else 0
        if FIXED_OPERAND_COUNT.get(mnemonic) != want:
            failures.append(f"FIXED_OPERAND_COUNT[{mnemonic!r}] should be {want} "
                            f"per RM014E {fmt}")
    # Fingerprint of all 192 counts as extracted from RM014E on 2026-12-01. Any
    # change to the table must come from the manual, and then update this.
    fingerprint = hashlib.sha256(",".join(
        f"{m}={n}" for m, n in sorted(FIXED_OPERAND_COUNT.items())).encode()).hexdigest()
    if fingerprint != "7f63d773980a56d799123d7840dedb9b2a45f2ae6bb80b558092f7d5df274791":
        failures.append("FIXED_OPERAND_COUNT differs from the counts extracted from "
                        "RM014E; check the change against the manual, then update "
                        f"the fingerprint to {fingerprint}")
    # Variable operand lists and expression instructions must never get a count.
    for mnemonic in ("JSR", "SBR", "RET", "CMP", "CPT", "FAL", "FSC"):
        if mnemonic in FIXED_OPERAND_COUNT:
            failures.append(f"{mnemonic} must not be in FIXED_OPERAND_COUNT")
    checks.append(("JSR with parameters is not split",
                   ascii_to_neutral("JSR Sub_A 2 In_1 In_2 Ret_1 EOR"),
                   "JSR(Sub_A,2,In_1,In_2,Ret_1);"))
    # A surplus that cannot be an instruction name stays an operand, but warns.
    odd = convert("XIC Tag_A Zone[2].Bit OTE Tag_B EOR")
    checks.append(("Surplus non-name operand is kept", odd.output,
                   "XIC(Tag_A,Zone[2].Bit)OTE(Tag_B);"))
    if not any(w.startswith("Rung 0: XIC takes 1 operand but has more (Zone[2].Bit")
               for w in odd.warnings):
        failures.append(f"surplus non-name operand raised no warning: {odd.warnings}")
    if not any("XIC takes 1 operand but has more" in w
               for w in convert('XIC Tag_A "B C" EOR').warnings):
        failures.append("a surplus quoted operand raised no warning")
    # Valid rungs raise no operand-count warning, and a registered AOI none at all.
    for label, sample in (("canonical", CANON_ASCII), ("nested", NESTED_ASCII),
                          ("expressions", EXPR_ASCII), ("CMP/FAL/FSC", EXPR2_ASCII),
                          ("unquoted expressions", EXPR2_ASCII.replace('"', "")),
                          ("noisy", _noisy_ascii()), ("highlight sample", hl_ascii)):
        if any(" operand" in w and w.startswith("Rung ") for w in convert(sample).warnings):
            failures.append(f"valid {label} ASCII raised an operand-count warning")
    INSTRUCTION_SET.add("Example_Aoi_1")
    try:
        registered = convert("XIC Motor_On Example_Aoi_1 Tag_A Tag_B EOR")
    finally:
        INSTRUCTION_SET.discard("Example_Aoi_1")
    checks.append(("Registered AOI after XIC converts with no warning",
                   repr((registered.output, registered.warnings)),
                   repr(("XIC(Motor_On)Example_Aoi_1(Tag_A,Tag_B);", []))))

    # 12. Batch Replace.
    def _batch(text, finds, values, match_case=False, whole_word=False,
               include_comments=False) -> str:
        return repr(batch_replace(text, finds, values, match_case=match_case,
                                  whole_word=whole_word,
                                  include_comments=include_comments))

    def _status(text, finds, match_case=False, whole_word=False,
                include_comments=False) -> str:
        return repr(batch_status(text, finds, match_case=match_case,
                                 whole_word=whole_word,
                                 include_comments=include_comments))

    for label, got, want in (
        ("Batch: needle is escaped", needle_pattern("a[1].b", False), r"a\[1\]\.b"),
        ("Batch: whole-word needle", needle_pattern("a", True), r"(?<!\w)a(?!\w)"),
        ("Batch: two columns swap names",
         _batch("XIC(Tag_A)OTE(Tag_B);", ["Tag_A", "Tag_B"], ["Tag_B", "Tag_A"]),
         repr(("XIC(Tag_B)OTE(Tag_A);", [1, 1]))),
        ("Batch: longest find wins",
         _batch("VFD_10 VFD_101", ["VFD_10", "VFD_101"], ["P", "Q"]),
         repr(("P Q", [1, 1]))),
        ("Batch: whole word falls back to the shorter find",
         _batch("Motor_1.Run Motor_10", ["Motor_1", "Motor_1.Ru"], ["M", "N"],
                whole_word=True),
         repr(("M.Run Motor_10", [1, 0]))),
        ("Batch: finds and values are stripped",
         _batch("XIC(Tag_A)", [" Tag_A\n", "  "], ["\tTag_C ", "Z"]),
         repr(("XIC(Tag_C)", [1, 0]))),
        ("Batch: blank value keeps the original and counts",
         _batch("tag_a Tag_A", ["TAG_A"], [" "]), repr(("tag_a Tag_A", [2]))),
        ("Batch: match case",
         _batch("tag_a Tag_A", ["Tag_A"], ["X"], match_case=True),
         repr(("tag_a X", [1]))),
        ("Batch: replacement is literal",
         _batch("Tag_A", ["Tag_A"], [r"\1\n\g<0>"]), repr((r"\1\n\g<0>", [1]))),
        ("Batch: comment lines are skipped",
         _batch("// Tag_A\nXIC(Tag_A);\n  // Tag_A", ["Tag_A"], ["X"]),
         repr(("// Tag_A\nXIC(X);\n  // Tag_A", [1]))),
        ("Batch: comment lines included",
         _batch("// Tag_A\nXIC(Tag_A);", ["Tag_A"], ["X"], include_comments=True),
         repr(("// X\nXIC(X);", [2]))),
        ("Batch: no finds", _batch("Tag_A", ["", " "], ["X", "Y"]),
         repr(("Tag_A", [0, 0]))),
        ("Batch status",
         _status("XIC(VFD_101)OTE(Lamp);",
                 ["VFD_101", " ", "vfd_101", "VFD_10", "Horn", "Lamp"]),
         repr(["found", "blank", "duplicate", "shadowed", "not found", "found"])),
        ("Batch status: match case",
         _status("Tag_A", ["Tag_A", "tag_a"], match_case=True),
         repr(["found", "not found"])),
        ("Batch status: whole word",
         _status("VFD_101", ["VFD_10"], whole_word=True), repr(["not found"])),
        ("Batch status: only in a comment",
         _status("// Tag_A\nXIC(B);", ["Tag_A"]), repr(["not found"])),
        ("Batch status: comments included",
         _status("// Tag_A\nXIC(B);", ["Tag_A"], include_comments=True),
         repr(["found"])),
    ):
        checks.append((label, got, want))
    # The replaced text still converts, in both directions.
    for label, source, want in (
        ("Neutral", "XIC(VFD_101.Run)OTE(Motor_1);",
         "XIC VFD_202.Run OTE Motor_2 EOR"),
        ("ASCII", "XIC VFD_101.Run OTE Motor_1 EOR",
         "XIC(VFD_202.Run)OTE(Motor_2);"),
    ):
        replaced, _ = batch_replace(source, ["VFD_101", "Motor_1"],
                                    ["VFD_202", "Motor_2"], match_case=False,
                                    whole_word=False, include_comments=False)
        checks.append((f"Batch: replaced {label} converts",
                       convert(replaced).output, want))

    for label, got, want in checks:
        if got != want:
            failures.append(_diff(label, got, want))

    total = len(checks) + 3
    passed = total - len(failures)

    if verbose:
        print(f"{APP_TITLE} {__version__}\nSelf-test\n" + "-" * 60)
        for label, got, want in checks:
            print(f"  [{'PASS' if got == want else 'FAIL'}] {label}")
        print("-" * 60)
        if failures:
            print(f"{len(failures)} FAILURE(S):\n")
            for f in failures:
                print(f + "\n")
        else:
            print(f"All checks passed ({len(checks)} conversions + detection + "
                  f"newline-free + AOI passthrough).")
        print(f"Known instruction set: {len(INSTRUCTION_SET)} mnemonics "
              f"= {len(KNOWN_INSTRUCTIONS)} from 1756-RM014E-EN-P pp. 211-222 "
              f"+ {len(V36_MNEMONIC_UPDATES)} renamed in Logix v36 "
              f"+ {len(AOI_INSTRUCTIONS)} user AOI(s).")

    return passed, total, failures


# ---------------------------------------------------------------------------
# Saved settings
# ---------------------------------------------------------------------------
HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


def settings_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Studio5000RungConverter", "settings.json")


def load_syntax_colors() -> dict[str, str]:
    """Read the saved palette, falling back to the defaults for anything missing
    or malformed. Never raises -- a bad settings file just means defaults."""
    colors = dict(DEFAULT_SYNTAX_COLORS)
    try:
        with open(settings_path(), encoding="utf-8") as fh:
            saved = json.load(fh)
    except (OSError, ValueError):
        return colors
    for key, value in (saved.get("syntax_colors") or {}).items():
        if key in colors and isinstance(value, str) and HEX_COLOR.match(value):
            colors[key] = value
    return colors


def save_syntax_colors(colors: dict[str, str]) -> bool:
    path = settings_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"syntax_colors": colors}, fh, indent=2)
    except OSError:
        return False
    return True


# ---------------------------------------------------------------------------
# Crash and error reports
# ---------------------------------------------------------------------------
# A Python error inside a GUI action is caught by Tk and shown in a dialog; the
# app keeps running. A hard crash (a fatal Python error or an access violation)
# ends the process before it can show anything, so faulthandler writes the
# details to crash-<pid>.log as it dies. A clean exit deletes that log, so one
# that is still there and not empty at the next start means a crash; it is
# renamed to "Crash report <time>.txt" and shown.
ERROR_LOG_NAME = "errors.log"
ERROR_LOG_MAX = 1_000_000           # bytes; the log starts over beyond this
_crash_log: dict = {}


def crash_dir() -> str:
    return os.path.dirname(settings_path())


def collect_crash_reports() -> list[tuple[str, str]]:
    """Reports left by earlier runs that crashed, as [(saved path, text)]."""
    import glob
    import time

    reports: list[tuple[str, str]] = []
    folder = crash_dir()
    for path in sorted(glob.glob(os.path.join(folder, "crash-*.log"))):
        try:
            if os.path.getsize(path) == 0:
                os.remove(path)     # fails harmlessly if another instance has it open
                continue
            stamp = time.strftime("%Y-%m-%d %H%M%S", time.localtime(os.path.getmtime(path)))
            saved = os.path.join(folder, f"Crash report {stamp}.txt")
            os.replace(path, saved)
            with open(saved, encoding="utf-8", errors="replace") as fh:
                reports.append((saved, fh.read()))
        except OSError:
            continue
    return reports


def _redirect_c_stderr(path: str) -> int | None:
    """Point the C runtime's stderr at path; return its file descriptor.

    A --windowed exe has no stderr at all, so a "Fatal Python error: ..." line
    would go nowhere. It must be the C runtime Python itself writes through.
    The PyInstaller exe loads two copies of ucrtbase.dll, Windows' own and one
    bundled beside python312.dll. Python reaches the CRT through API-set names,
    which Windows maps to its own copy, while a bare "ucrtbase" picks the bundled
    one (seen 2026-10-30). Loading by the same API-set name gets Python's copy.
    """
    try:
        import ctypes

        ucrt = ctypes.CDLL("api-ms-win-crt-stdio-l1-1-0")
        ucrt.__acrt_iob_func.restype = ctypes.c_void_p
        ucrt.__acrt_iob_func.argtypes = [ctypes.c_uint]
        ucrt._wfreopen.restype = ctypes.c_void_p
        ucrt._wfreopen.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p]
        ucrt._fileno.argtypes = [ctypes.c_void_p]
        stream = ucrt.__acrt_iob_func(2)
        if not ucrt._wfreopen(path, "w", stream):
            return None
        fd = ucrt._fileno(stream)
        _crash_log["ucrt"], _crash_log["stream"] = ucrt, stream
        return fd if fd >= 0 else None
    except (OSError, AttributeError):
        return None


def start_crash_log() -> None:
    """Have faulthandler write a crash report for this run."""
    import faulthandler

    folder = crash_dir()
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        return
    path = os.path.join(folder, f"crash-{os.getpid()}.log")
    fd = _redirect_c_stderr(path) if sys.stderr is None and sys.platform == "win32" else None
    try:
        if fd is None:
            _crash_log["file"] = open(path, "w", encoding="utf-8")
            faulthandler.enable(file=_crash_log["file"], all_threads=True)
        else:
            faulthandler.enable(file=fd, all_threads=True)
    except (OSError, ValueError):
        return
    _crash_log["path"] = path


def stop_crash_log() -> None:
    """A clean exit: disarm faulthandler and delete this run's empty log."""
    import faulthandler

    path = _crash_log.pop("path", None)
    if path is None:
        return
    faulthandler.disable()
    if "file" in _crash_log:
        _crash_log.pop("file").close()
    if "stream" in _crash_log:
        _crash_log["ucrt"]._wfreopen("NUL", "w", _crash_log.pop("stream"))
    try:
        os.remove(path)
    except OSError:
        pass


def crash_summary(text: str) -> str:
    """The line of a crash report that says what went wrong."""
    for line in text.splitlines():
        if line.startswith(("Fatal Python error:", "Windows fatal exception:")):
            return line.strip()
    return next((line.strip() for line in text.splitlines() if line.strip()),
                "No details were recorded.")


def log_error(details: str) -> str | None:
    """Append an error report to errors.log; return the log's path."""
    import time

    path = os.path.join(crash_dir(), ERROR_LOG_NAME)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        mode = "w" if os.path.exists(path) and os.path.getsize(path) > ERROR_LOG_MAX else "a"
        with open(path, mode, encoding="utf-8") as fh:
            fh.write(f"===== {time.strftime('%Y-%m-%d %H:%M:%S')}  version {__version__}\n"
                     f"{details}\n")
    except OSError:
        return None
    return path


# ---------------------------------------------------------------------------
# Drag and drop from other programs (Windows OLE)
# ---------------------------------------------------------------------------
# Tk cannot accept drops from other programs, so this is a minimal OLE
# IDropTarget built with ctypes. Dragging rungs out of Studio offers plain text
# and a file list (CF_HDROP) naming a rung scrap Studio has just written to
# %TEMP%. Only the scrap carries comments, so a file wins over text. Explorer
# offers CF_HDROP too, so files dragged from a folder load the same way.
# Only DROPEFFECT_COPY is ever accepted, so the source never deletes what was
# dragged.
CF_UNICODETEXT = 13
CF_HDROP = 15
DROP_POLL_MS = 100


def parse_hdrop(data: bytes) -> list[str]:
    """The paths in a CF_HDROP block (a DROPFILES header, then a NUL-separated,
    double-NUL-terminated list in ANSI or UTF-16)."""
    if len(data) < 20:
        return []
    offset = int.from_bytes(data[0:4], "little")
    wide = int.from_bytes(data[16:20], "little")
    raw = data[offset:]
    text = raw.decode("utf-16-le", errors="replace") if wide else raw.decode("mbcs", errors="replace")
    files: list[str] = []
    for name in text.split("\0"):
        if not name:
            break
        files.append(name)
    return files


class DropTarget:
    """Registers a top-level Tk window as an OLE drop target.

    Each drop appends (files, data, text) to `pending`: files is the dropped paths
    (possibly empty), data the bytes of the first file, read during the drop
    because Studio may delete its scrap afterwards, and text the dropped plain
    text when no file came with it. The app polls `pending` from its own event
    loop.

    The OLE methods below must never call Tk. OLE calls them from inside Tk's
    event loop, and a Tk call there makes the next Python callback abort the
    process with "Fatal Python error: PyEval_RestoreThread" (seen 2026-10-30).
    """

    def __init__(self, toplevel_id: int):
        import collections
        import ctypes
        from ctypes import wintypes as wt

        self._ct, self._wt = ctypes, wt
        self.pending: collections.deque = collections.deque()
        self._ole32 = ctypes.WinDLL("ole32")
        self._kernel32 = ctypes.WinDLL("kernel32")
        user32 = ctypes.WinDLL("user32")
        user32.GetParent.restype = wt.HWND
        user32.GetParent.argtypes = [wt.HWND]
        self._kernel32.GlobalLock.restype = ctypes.c_void_p
        self._kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        self._kernel32.GlobalSize.restype = ctypes.c_size_t
        self._kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
        self._kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        self._ole32.RegisterDragDrop.argtypes = [wt.HWND, ctypes.c_void_p]
        self._ole32.RevokeDragDrop.argtypes = [wt.HWND]
        self._ole32.ReleaseStgMedium.argtypes = [ctypes.c_void_p]

        class FORMATETC(ctypes.Structure):
            _fields_ = [("cfFormat", wt.WORD), ("ptd", ctypes.c_void_p),
                        ("dwAspect", wt.DWORD), ("lindex", wt.LONG), ("tymed", wt.DWORD)]

        class STGMEDIUM(ctypes.Structure):
            _fields_ = [("tymed", wt.DWORD), ("handle", ctypes.c_void_p),
                        ("pUnkForRelease", ctypes.c_void_p)]

        self._FORMATETC, self._STGMEDIUM = FORMATETC, STGMEDIUM
        self._accept = False

        hresult, pdword = ctypes.c_long, ctypes.POINTER(wt.DWORD)
        # POINTL is 8 bytes, which the x64 ABI passes like a 64-bit integer.
        qi = ctypes.WINFUNCTYPE(hresult, ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.POINTER(ctypes.c_void_p))
        ref = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)
        enter = ctypes.WINFUNCTYPE(hresult, ctypes.c_void_p, ctypes.c_void_p, wt.DWORD,
                                   ctypes.c_uint64, pdword)
        over = ctypes.WINFUNCTYPE(hresult, ctypes.c_void_p, wt.DWORD, ctypes.c_uint64, pdword)
        leave = ctypes.WINFUNCTYPE(hresult, ctypes.c_void_p)
        # IUnknown, IDropTarget methods in vtable order. The object is static, so
        # AddRef and Release just return 1.
        self._callbacks = [qi(self._query_interface), ref(lambda this: 1),
                           ref(lambda this: 1), enter(self._drag_enter),
                           over(self._drag_over), leave(lambda this: 0), enter(self._drop)]
        self._vtable = (ctypes.c_void_p * len(self._callbacks))(
            *[ctypes.cast(cb, ctypes.c_void_p) for cb in self._callbacks])
        self._object = ctypes.c_void_p(ctypes.addressof(self._vtable))
        self.pointer = ctypes.addressof(self._object)     # the IDropTarget*

        hr = self._ole32.OleInitialize(None)
        if hr not in (0, 1):                # S_OK, S_FALSE (already initialised)
            raise OSError(f"OleInitialize failed: 0x{hr & 0xFFFFFFFF:08X}")
        self.hwnd = user32.GetParent(toplevel_id)    # Tk's outer frame window
        if not self.hwnd:
            raise OSError("The window has no frame yet; register after it is mapped.")
        hr = self._ole32.RegisterDragDrop(self.hwnd, self.pointer)
        if hr != 0:
            raise OSError(f"RegisterDragDrop failed: 0x{hr & 0xFFFFFFFF:08X}")

    def revoke(self) -> None:
        if self.hwnd:
            self._ole32.RevokeDragDrop(self.hwnd)
            self.hwnd = None

    # -- COM plumbing ---------------------------------------------------------
    _IIDS = (bytes.fromhex("0000000000000000C000000000000046"),     # IUnknown
             bytes.fromhex("2201000000000000C000000000000046"))     # IDropTarget

    def _query_interface(self, this, riid, ppv):
        if self._ct.string_at(riid, 16) in self._IIDS:
            ppv[0] = this
            return 0
        ppv[0] = None
        return -2147467262                  # E_NOINTERFACE

    def _vcall(self, obj, index, restype, argtypes, *args):
        ct = self._ct
        vtbl = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p)))[0]
        return ct.WINFUNCTYPE(restype, ct.c_void_p, *argtypes)(vtbl[index])(obj, *args)

    def _formatetc(self, cf):
        return self._FORMATETC(cf, None, 1, -1, 1)     # DVASPECT_CONTENT, TYMED_HGLOBAL

    def _has(self, dataobj, cf) -> bool:
        fe = self._formatetc(cf)
        return self._vcall(dataobj, 5, self._ct.c_long, [self._ct.POINTER(self._FORMATETC)],
                           self._ct.byref(fe)) == 0

    def _get(self, dataobj, cf) -> bytes | None:
        ct, k32 = self._ct, self._kernel32
        fe, med = self._formatetc(cf), self._STGMEDIUM()
        hr = self._vcall(dataobj, 3, ct.c_long,
                         [ct.POINTER(self._FORMATETC), ct.POINTER(self._STGMEDIUM)],
                         ct.byref(fe), ct.byref(med))
        if hr != 0:
            return None
        try:
            if med.tymed != 1:
                return None
            p = k32.GlobalLock(med.handle)
            if not p:
                return None
            data = ct.string_at(p, k32.GlobalSize(med.handle))
            k32.GlobalUnlock(med.handle)
            return data
        finally:
            self._ole32.ReleaseStgMedium(ct.byref(med))

    def _effect(self, peff) -> None:
        peff[0] = 1 if self._accept and peff[0] & 1 else 0     # DROPEFFECT_COPY / NONE

    def _drag_enter(self, this, dataobj, keys, pt, peff):
        try:
            self._accept = self._has(dataobj, CF_HDROP) or self._has(dataobj, CF_UNICODETEXT)
        except Exception:
            self._accept = False
        self._effect(peff)
        return 0

    def _drag_over(self, this, keys, pt, peff):
        self._effect(peff)
        return 0

    def _drop(self, this, dataobj, keys, pt, peff):
        files: list[str] = []
        data = text = None
        try:
            if self._accept and peff[0] & 1:
                block = self._get(dataobj, CF_HDROP)
                files = parse_hdrop(block) if block else []
                if files:
                    try:
                        with open(files[0], "rb") as fh:
                            data = fh.read()
                    except OSError:
                        data = None
                else:
                    raw = self._get(dataobj, CF_UNICODETEXT)
                    if raw:
                        text = raw.decode("utf-16-le", errors="replace").split("\0", 1)[0]
        except Exception:
            files, data, text = [], None, None
        self._effect(peff)
        self._accept = False
        if files or text:
            self.pending.append((files, data, text))     # no Tk calls here
        return 0


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------
def launch_gui() -> None:
    import tkinter as tk
    from tkinter import colorchooser, filedialog, messagebox, ttk
    from tkinter import font as tkfont

    MONO = ("Consolas", 10)
    GUTTER_BG = "#f0f0f0"
    GUTTER_FG = "#808080"
    WARN_BG = "#fff4c2"
    WARN_FG = "#6b5300"
    ERR_BG = "#ffd9d9"
    ERR_FG = "#8a1f1f"
    FIND_ALL_BG = "#c9c9c9"
    FOUND_BG = "#d9f2d0"         # Batch Replace: a row 0 string that is found
    # Why a row 0 cell of the Batch Replace table is yellow.
    BATCH_HINTS = {
        BATCH_MISSING: "Not found in the input.",
        BATCH_DUPLICATE: "Same as an earlier column, which takes every match, so "
                         "this one replaces nothing.",
        BATCH_SHADOWED: "Only found inside or overlapping another column's match, "
                        "so this column replaces nothing.",
    }

    def work_area(widget) -> tuple[int, int, int, int]:
        """(left, top, right, bottom) of the usable screen that `widget` is on."""
        try:
            import ctypes
            from ctypes import wintypes

            class MonitorInfo(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                            ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

            user32 = ctypes.WinDLL("user32")     # our own, so argtypes stay ours
            user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            user32.MonitorFromPoint.restype = ctypes.c_void_p
            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p,
                                               ctypes.POINTER(MonitorInfo)]
            point = wintypes.POINT(widget.winfo_rootx(), widget.winfo_rooty())
            info = MonitorInfo(cbSize=ctypes.sizeof(MonitorInfo))
            if user32.GetMonitorInfoW(user32.MonitorFromPoint(point, 2),
                                      ctypes.byref(info)):
                work = info.rcWork
                return work.left, work.top, work.right, work.bottom
        except (AttributeError, OSError):
            pass                                  # not Windows
        return 0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight()

    def wrapped_rows(line: str, cols: int) -> int:
        """Display lines a monospaced `line` takes in a word-wrapping Text `cols`
        characters wide. Where unsure it errs high, never low."""
        line = line.rstrip()                # trailing spaces don't wrap
        rows, start = 1, 0
        while len(line) - start > cols:
            space = line.rfind(" ", start, start + cols + 1)
            start = space + 1 if space >= 0 else start + cols
            rows += 1
        return rows

    class ProxyText(tk.Text):
        """A Text widget that emits <<Changed>> for edits and scrolls, including
        programmatic ones, so the gutter can stay in sync."""

        def __init__(self, master, **kw):
            super().__init__(master, **kw)
            self.edit_serial = 0         # bumped on every content change
            self._orig = str(self) + "_orig"
            self.tk.call("rename", str(self), self._orig)
            self.tk.createcommand(str(self), self._proxy)

        def _proxy(self, *args):
            try:
                result = self.tk.call((self._orig,) + args)
            except tk.TclError:
                return ""
            if args and args[0] in ("insert", "delete", "replace"):
                self.edit_serial += 1
            if args and args[0] in ("insert", "delete", "replace", "yview", "xview", "see"):
                try:
                    self.event_generate("<<Changed>>", when="tail")
                except tk.TclError:
                    pass
            return result

    class RungPane(ttk.Frame):
        """A monospaced text pane with a rung-number gutter on its left.

        The gutter numbers rungs starting at 0, matching Studio. This works because
        the pane displays one rung per line -- display only; the copied/saved text
        is always the single-line form.
        """

        def __init__(self, master, editable: bool, on_change=None):
            super().__init__(master)
            self.on_change = on_change
            self._syncing = False
            self.partner: RungPane | None = None
            self.sync_scroll = None       # tk.BooleanVar, injected by the app

            self.gutter = tk.Canvas(self, width=46, bg=GUTTER_BG, highlightthickness=0,
                                    borderwidth=0)
            self.gutter.pack(side="left", fill="y")

            self.vbar = ttk.Scrollbar(self, orient="vertical", command=self._on_vbar)
            self.vbar.pack(side="right", fill="y")

            self.hbar = ttk.Scrollbar(self, orient="horizontal")
            self.text = ProxyText(
                self, wrap="none", font=MONO, undo=True, maxundo=-1,
                autoseparators=True, borderwidth=0, highlightthickness=1,
                yscrollcommand=self._on_yscroll, xscrollcommand=self.hbar.set,
            )
            self.hbar.config(command=self.text.xview)
            self.hbar.pack(side="bottom", fill="x")
            self.text.pack(side="left", fill="both", expand=True)

            self.editable = editable
            if not editable:
                self.text.config(state="disabled", background="#fafafa")

            self.text.bind("<Double-Button-1>", self._on_double_click)
            for key, forward in (("Left", False), ("Right", True)):
                self.text.bind(f"<Control-{key}>",
                               lambda e, f=forward: self._on_word_key(f, False))
                self.text.bind(f"<Control-Shift-{key}>",
                               lambda e, f=forward: self._on_word_key(f, True))
            for key, forward in (("Up", False), ("Down", True)):
                self.text.bind(f"<Control-{key}>",
                               lambda e, f=forward: self._on_rung_key(f, False))
                self.text.bind(f"<Control-Shift-{key}>",
                               lambda e, f=forward: self._on_rung_key(f, True))
            self.text.bind("<<Changed>>", lambda e: self._schedule_redraw())
            self.text.bind("<Configure>", lambda e: self._schedule_redraw())
            self.text.bind("<KeyRelease>", self._on_edit)
            self.text.bind("<<Paste>>", self._on_paste)
            self.text.bind("<<Cut>>", self._on_edit)
            self.text.bind("<MouseWheel>", lambda e: self._schedule_redraw())
            self._redraw_job = None
            self._pending_paste = False
            self._numbers: list[int | None] = []
            self._numbers_serial = -1

        # -- scrolling ----------------------------------------------------
        def _on_vbar(self, *args):
            self.text.yview(*args)

        def _on_yscroll(self, first, last):
            self.vbar.set(first, last)
            self._schedule_redraw()
            if (self.partner is not None and self.sync_scroll is not None
                    and self.sync_scroll.get() and not self._syncing):
                self.partner._syncing = True
                try:
                    self.partner.text.yview_moveto(float(first))
                finally:
                    self.partner._syncing = False

        # -- editing ------------------------------------------------------
        def _on_edit(self, _event=None):
            self._schedule_redraw()
            if self.on_change:
                self.on_change(paste=False)

        def _on_paste(self, _event=None):
            # Let Tk insert the text first, then reformat: a Studio paste is a
            # single-line blob and the user wants to see it as one rung per line.
            self.after_idle(lambda: self.on_change(paste=True) if self.on_change else None)

        # -- content ------------------------------------------------------
        def get(self) -> str:
            return self.text.get("1.0", "end-1c")

        def set(self, value: str, keep_view: bool = False) -> None:
            first = self.text.yview()[0]
            was_disabled = str(self.text.cget("state")) == "disabled"
            if was_disabled:
                self.text.config(state="normal")
            self.text.delete("1.0", "end")
            self.text.insert("1.0", value)
            if was_disabled:
                self.text.config(state="disabled")
            if keep_view:
                self.text.yview_moveto(first)
            self._schedule_redraw()

        # -- syntax highlighting ------------------------------------------
        def configure_syntax(self, colors: dict) -> None:
            for category in SYNTAX_CATEGORIES:
                self.text.tag_configure(category,
                                        foreground=colors[category])
            # Background only, so it composes with the foreground syntax colours.
            self.text.tag_configure(TAG_FIND_ALL, background=FIND_ALL_BG)
            # Keep the selection readable on top of coloured tokens.
            self.text.tag_raise("sel")

        def highlight_matches(self, ranges) -> None:
            """Grey-background every other occurrence of the current find term.

            The active match keeps the normal blue selection: 'sel' is raised above
            this tag, so the one Replace will act on stays visually distinct.
            """
            self.text.tag_remove(TAG_FIND_ALL, "1.0", "end")
            for line, start, end in ranges:
                if end > start:
                    self.text.tag_add(TAG_FIND_ALL, f"{line}.{start}", f"{line}.{end}")
            self.text.tag_raise("sel")

        def apply_spans(self, spans) -> None:
            for category in SYNTAX_CATEGORIES:
                self.text.tag_remove(category, "1.0", "end")
            for line, start, end, category in spans:
                if end > start:
                    self.text.tag_add(category, f"{line}.{start}", f"{line}.{end}")
            self.text.tag_raise("sel")

        # -- double-click selection ---------------------------------------
        def select_word_at(self, line: int, col: int) -> tuple[int, int] | None:
            """Range of the token at (line, col), bounded by WORD_DELIMITERS.

            Returns None when the click lands on whitespace. Clicking directly on
            a non-space delimiter selects just that character.
            """
            body = self.text.get(f"{line}.0", f"{line}.end")
            if not body:
                return None
            col = min(col, len(body) - 1)
            if body[col] in WORD_DELIMITERS:
                return None if body[col].isspace() else (col, col + 1)
            start = col
            while start > 0 and body[start - 1] not in WORD_DELIMITERS:
                start -= 1
            end = col
            while end < len(body) and body[end] not in WORD_DELIMITERS:
                end += 1
            return (start, end)

        def _on_double_click(self, event):
            index = self.text.index(f"@{event.x},{event.y}")
            line, col = (int(part) for part in str(index).split("."))
            span = self.select_word_at(line, col)
            self.text.tag_remove("sel", "1.0", "end")
            if span:
                start, end = span
                self.text.tag_add("sel", f"{line}.{start}", f"{line}.{end}")
                self.text.mark_set("insert", f"{line}.{end}")
                # Anchor the selection at the word's start, so Ctrl+Shift+Right
                # after a double-click grows it instead of restarting mid-word.
                anchor = self.text.tk.call("::tk::TextAnchor", str(self.text))
                self.text.mark_set(anchor, f"{line}.{start}")
            else:
                self.text.mark_set("insert", index)
            return "break"      # suppress Tk's own whole-rung word selection

        # -- Ctrl+Left / Ctrl+Right ---------------------------------------
        def next_word_end(self, index: str) -> str:
            """Index just past the end of the next word after `index`.

            Skips delimiters (line breaks included), then the word itself, so
            Ctrl+Right stops at the end of each word and Ctrl+Shift+Right selects
            exactly what a double-click on that word would."""
            line, col = (int(part) for part in self.text.index(index).split("."))
            last = int(self.text.index("end-1c").split(".")[0])
            body = self.text.get(f"{line}.0", f"{line}.end")
            while True:
                while col < len(body) and body[col] in WORD_DELIMITERS:
                    col += 1
                if col < len(body) or line >= last:
                    break
                line, col = line + 1, 0
                body = self.text.get(f"{line}.0", f"{line}.end")
            while col < len(body) and body[col] not in WORD_DELIMITERS:
                col += 1
            return f"{line}.{col}"

        def prev_word_start(self, index: str) -> str:
            """Index of the start of the word before `index` (Ctrl+Left)."""
            line, col = (int(part) for part in self.text.index(index).split("."))
            body = self.text.get(f"{line}.0", f"{line}.end")
            col = min(col, len(body))
            while True:
                while col > 0 and body[col - 1] in WORD_DELIMITERS:
                    col -= 1
                if col > 0 or line <= 1:
                    break
                line -= 1
                body = self.text.get(f"{line}.0", f"{line}.end")
                col = len(body)
            while col > 0 and body[col - 1] not in WORD_DELIMITERS:
                col -= 1
            return f"{line}.{col}"

        def _on_word_key(self, forward: bool, extend: bool):
            target = (self.next_word_end if forward else self.prev_word_start)("insert")
            # Tk's own helpers, as its class bindings use: TextKeySelect keeps the
            # selection anchor, so Shift extends from where the selection began.
            proc = "::tk::TextKeySelect" if extend else "::tk::TextSetCursor"
            self.text.tk.call(proc, str(self.text), target)
            return "break"      # suppress Tk's whitespace-only word jump

        # -- Ctrl+Up / Ctrl+Down ------------------------------------------
        # A rung is one pane line with a gutter number; comment lines above it
        # are skipped. Under word wrap a long rung is still one line, so the jump
        # passes all of its screen rows.
        def next_rung_start(self, index: str) -> str:
            """Start of the next rung below `index`, else the end of the text."""
            line = int(self.text.index(index).split(".")[0])
            numbers = self.rung_numbers()
            for other in range(line + 1, len(numbers) + 1):
                if numbers[other - 1] is not None:
                    return f"{other}.0"
            return self.text.index("end-1c")

        def prev_rung_start(self, index: str) -> str:
            """Start of the rung `index` is in if it's past that start (as with
            Ctrl+Up in a word processor), else of the rung above, else 1.0."""
            line, col = (int(part) for part in self.text.index(index).split("."))
            numbers = self.rung_numbers()
            if col > 0 and line <= len(numbers) and numbers[line - 1] is not None:
                return f"{line}.0"
            for other in range(line - 1, 0, -1):
                if numbers[other - 1] is not None:
                    return f"{other}.0"
            return "1.0"

        def _on_rung_key(self, forward: bool, extend: bool):
            target = (self.next_rung_start if forward else self.prev_rung_start)("insert")
            proc = "::tk::TextKeySelect" if extend else "::tk::TextSetCursor"
            self.text.tk.call(proc, str(self.text), target)
            return "break"      # suppress Tk's blank-line paragraph jump

        def set_wrap(self, wrap: bool) -> None:
            self.text.config(wrap="word" if wrap else "none")
            if wrap:
                self.hbar.pack_forget()
            else:
                self.hbar.pack(side="bottom", fill="x", before=self.text)
            self._schedule_redraw()

        # -- gutter -------------------------------------------------------
        def _schedule_redraw(self):
            if self._redraw_job is None:
                self._redraw_job = self.after_idle(self._redraw_gutter)

        def rung_numbers(self) -> list[int | None]:
            """Per pane line, the rung number to show: comment lines get None, and
            the other lines count up from 0. Recomputed only after an edit."""
            if self._numbers_serial != self.text.edit_serial:
                numbers: list[int | None] = []
                rung = 0
                for line in self.get().split("\n"):
                    if COMMENT_LINE.fullmatch(line):
                        numbers.append(None)
                    else:
                        numbers.append(rung)
                        rung += 1
                self._numbers = numbers
                self._numbers_serial = self.text.edit_serial
            return self._numbers

        def _redraw_gutter(self):
            self._redraw_job = None
            try:
                self.gutter.delete("all")
            except tk.TclError:
                return
            numbers = self.rung_numbers()
            last = int(self.text.index("end-1c").split(".")[0])
            index = self.text.index("@0,0")
            lineno = int(str(index).split(".")[0])
            while lineno <= last:
                info = self.text.dlineinfo(index)
                if info is None:
                    break
                rung = numbers[lineno - 1] if lineno - 1 < len(numbers) else None
                if rung is not None:
                    self.gutter.create_text(
                        40, info[1], anchor="ne", text=str(rung), font=MONO,
                        fill=GUTTER_FG,
                    )
                # Step to the START of the next logical line. "+1line" would keep the
                # column, which under word wrap lands on a continuation row.
                lineno += 1
                index = f"{lineno}.0"

    class HoverHint:
        """A small tooltip shown while the pointer rests on a widget."""

        DELAY_MS = 500

        def __init__(self, widget, text: str):
            self.widget, self.text = widget, text
            self.window = None
            self._job = None
            widget.bind("<Enter>", self._schedule, add="+")
            widget.bind("<Leave>", self.hide, add="+")
            widget.bind("<ButtonPress>", self.hide, add="+")

        def _schedule(self, _event=None):
            self.hide()
            self._job = self.widget.after(self.DELAY_MS, self.show)

        def show(self):
            self._job = None
            if (self.window is not None or not self.text
                    or not self.widget.winfo_ismapped()):
                return
            x = self.widget.winfo_rootx()
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 2
            self.window = tk.Toplevel(self.widget)
            self.window.wm_overrideredirect(True)
            self.window.wm_geometry(f"+{x}+{y}")
            tk.Label(self.window, text=self.text, background="#ffffe1",
                     relief="solid", borderwidth=1, padx=4, pady=1).pack()

        def hide(self, _event=None):
            if self._job is not None:
                self.widget.after_cancel(self._job)
                self._job = None
            if self.window is not None:
                self.window.destroy()
                self.window = None

    class TextCell:
        """One Neutral or ASCII cell: a Copy button and a preview icon."""

        def __init__(self, frame, copy_button, icon):
            self.frame, self.copy_button, self.icon = frame, copy_button, icon
            self.enabled = True

        def set_enabled(self, enabled: bool) -> None:
            self.enabled = enabled
            self.copy_button.state(["!disabled"] if enabled else ["disabled"])
            # A magnifying glass, drawn: emoji and rare glyphs look poor in Tk.
            colour = "#404040" if enabled else "#c0c0c0"
            self.icon.itemconfigure("lens", outline=colour)
            self.icon.itemconfigure("handle", fill=colour)

    class BatchTable(ttk.Frame):
        """The Batch Replace table. Row 0 holds the strings to find, each later row
        one routine's replacements. The two text columns copy or preview that
        row's whole routine.

        `side` is "input" or "output", `r` a row number and `k` a Rep column
        counted from 0 (k=0 is Rep1). The row numbers, headings and text columns
        sit on their own canvases, so they stay put while the Rep cells scroll.
        """

        MIN_ROWS = 2
        MIN_COLS = 2
        SIDES = ("input", "output")
        REFRESH_MS = 200
        PREVIEW_OPEN_MS = 150
        PREVIEW_CLOSE_MS = 300

        def __init__(self, master, app):
            super().__init__(master)
            self.app = app
            self.cells: list[list[tk.Entry]] = []       # cells[r][k]
            self.text_cells: list[list[TextCell]] = []  # text_cells[r][0 or 1]
            self.row_labels: list[tk.Label] = []
            self.rep_headings: list[tk.Label] = []
            self._n_cols = 0
            self._refresh_job = None
            self._open_job = None
            self._close_job = None
            self._loading = False
            self.menu: tk.Menu | None = None
            self.preview: tk.Toplevel | None = None
            self.preview_pane = None
            self.preview_message = None
            self.preview_key: tuple[int, str] | None = None
            self._preview_content = None
            self._wheel_tag = f"BatchWheel{id(self)}"

            bar = ttk.Frame(self)
            bar.pack(fill="x", pady=(2, 2))
            self.copy_input_all_button = ttk.Button(
                bar, text="Copy Input All", command=lambda: self.copy_all("input"))
            self.copy_input_all_button.pack(side="left")
            self.copy_output_all_button = ttk.Button(
                bar, text="Copy Output All", command=lambda: self.copy_all("output"))
            self.copy_output_all_button.pack(side="left", padx=(4, 0))

            # Every row and column has a fixed size, so the four parts line up.
            char = tkfont.Font(font=MONO).measure("0")
            probe_button = ttk.Button(self, text="Copy", width=5)
            probe_entry = tk.Entry(self, font=MONO)
            self.row_h = max(probe_button.winfo_reqheight(),
                             probe_entry.winfo_reqheight()) + 2
            self.num_w = char * 4 + 8
            self.text_w = probe_button.winfo_reqwidth() + 34
            self.rep_w = char * 22 + 8
            probe_button.destroy()
            probe_entry.destroy()

            grid = ttk.Frame(self)
            grid.pack(fill="both", expand=True)
            fixed_w = self.num_w + 2 * self.text_w

            def canvas(width, height):
                return tk.Canvas(grid, width=width, height=height, borderwidth=0,
                                 highlightthickness=0)

            self.corner = canvas(fixed_w, self.row_h)
            self.head = canvas(1, self.row_h)
            self.left = canvas(fixed_w, 1)
            self.body = canvas(1, 1)
            self.vbar = ttk.Scrollbar(grid, orient="vertical", command=self._yview)
            self.hbar = ttk.Scrollbar(grid, orient="horizontal", command=self._xview)
            self.corner.grid(row=0, column=0, sticky="nsew")
            self.head.grid(row=0, column=1, sticky="nsew")
            self.left.grid(row=1, column=0, sticky="nsew")
            self.body.grid(row=1, column=1, sticky="nsew")
            self.vbar.grid(row=1, column=2, sticky="ns")
            self.hbar.grid(row=2, column=1, sticky="ew")
            grid.rowconfigure(1, weight=1)
            grid.columnconfigure(1, weight=1)
            # No scroll increments: Tk would round a view to them, which can
            # leave the focused cell partly hidden.
            self.body.config(yscrollcommand=self.vbar.set, xscrollcommand=self.hbar.set)
            self.body.bind("<Configure>", lambda e: self._set_regions())

            self.side_headings = [
                self._heading(self.corner, self.num_w + i * self.text_w, self.text_w)
                for i in range(2)]
            self._heading(self.corner, 0, self.num_w)
            self.side_headings[0].config(text="Neutral")
            self.side_headings[1].config(text="ASCII")

            self.bind_class(self._wheel_tag, "<MouseWheel>", self._on_wheel)
            self.bind_class(self._wheel_tag, "<Shift-MouseWheel>", self._on_shift_wheel)
            for widget in (self.corner, self.head, self.left, self.body):
                self._wheel(widget)

            for _ in range(self.MIN_COLS):
                self._add_column()
            for _ in range(self.MIN_ROWS):
                self._add_row()

        # -- construction -------------------------------------------------
        def _wheel(self, *widgets):
            for widget in widgets:
                widget.bindtags((self._wheel_tag,) + widget.bindtags())

        def _place(self, canvas, widget, x, y, width):
            widget.item = canvas.create_window(x, y, anchor="nw", window=widget,
                                               width=width, height=self.row_h)

        def _heading(self, canvas, x, width):
            label = tk.Label(canvas, bg=GUTTER_BG, relief="groove", borderwidth=1,
                             font=("Segoe UI", 9, "bold"))
            self._place(canvas, label, x, 0, width)
            self._wheel(label)
            return label

        @property
        def n_rows(self) -> int:
            return len(self.cells)

        @property
        def n_cols(self) -> int:
            return self._n_cols

        def _add_column(self):
            k = self._n_cols
            self._n_cols += 1
            heading = self._heading(self.head, k * self.rep_w, self.rep_w)
            heading.config(text=f"Rep{k + 1}")
            self.rep_headings.append(heading)
            for r in range(len(self.cells)):
                self.cells[r].append(self._new_cell(r, k))
            self._set_regions()

        def _remove_column(self):
            self._n_cols -= 1
            heading = self.rep_headings.pop()
            self.head.delete(heading.item)
            heading.destroy()
            for row in self.cells:
                self._remove_cell(row.pop())
            self._set_regions()

        def _add_row(self):
            r = len(self.cells)
            y = r * self.row_h
            number = tk.Label(self.left, text=str(r), bg=GUTTER_BG, fg=GUTTER_FG,
                              font=MONO, relief="groove", borderwidth=1)
            self._place(self.left, number, 0, y, self.num_w)
            self._wheel(number)
            self.row_labels.append(number)
            self.text_cells.append([self._new_text_cell(r, i) for i in range(2)])
            self.cells.append([])
            for k in range(self._n_cols):
                self.cells[r].append(self._new_cell(r, k))
            self._set_regions()

        def _remove_row(self):
            number = self.row_labels.pop()
            self.left.delete(number.item)
            number.destroy()
            for cell in self.text_cells.pop():
                self.left.delete(cell.frame.item)
                cell.frame.destroy()
            for entry in self.cells.pop():
                self._remove_cell(entry)
            self._set_regions()

        def _new_cell(self, r, k):
            var = tk.StringVar(self)
            entry = tk.Entry(self.body, textvariable=var, font=MONO, relief="solid",
                             borderwidth=1, highlightthickness=1, bg="white",
                             highlightcolor="#0078d7", highlightbackground="#e0e0e0")
            entry.var, entry.pos = var, (r, k)
            self._place(self.body, entry, k * self.rep_w, r * self.row_h, self.rep_w)
            self._wheel(entry)
            var.trace_add("write", lambda *a: self.schedule_refresh())
            entry.hint = HoverHint(entry, "")
            entry.bind("<FocusIn>", lambda e: self.see(*entry.pos))
            entry.bind("<FocusOut>", lambda e: self._loading or self.commit())
            entry.bind("<Tab>", lambda e: self._move(entry, "next"))
            entry.bind("<Shift-Tab>", lambda e: self._move(entry, "previous"))
            for key, where in (("<Return>", "down"), ("<KP_Enter>", "down"),
                               ("<Down>", "down"), ("<Up>", "up")):
                entry.bind(key, lambda e, w=where: self._move(entry, w))
            entry.bind("<<Paste>>", lambda e: self._paste(entry))
            # Tk's own Ctrl+H in an Entry deletes a character.
            entry.bind("<Control-h>",
                       lambda e: (self.app.toggle_find(True), "break")[1])
            entry.bind("<Button-3>",
                       lambda e: self._popup(self.cell_menu(*entry.pos), e))
            return entry

        def _remove_cell(self, entry):
            entry.hint.hide()
            self.body.delete(entry.item)
            entry.destroy()

        def _new_text_cell(self, r, i):
            side = self.SIDES[i]
            frame = tk.Frame(self.left, borderwidth=0)
            button = ttk.Button(frame, text="Copy", width=5, takefocus=False,
                                command=lambda: self.copy_row(r, side))
            button.pack(side="left", padx=(2, 0))
            icon = tk.Canvas(frame, width=22, height=22, borderwidth=0,
                             highlightthickness=0)
            icon.create_oval(4, 4, 14, 14, width=2, tags="lens")
            icon.create_line(13, 13, 19, 19, width=3, tags="handle")
            icon.pack(side="right", padx=(0, 4))
            self._place(self.left, frame, self.num_w + i * self.text_w,
                        r * self.row_h, self.text_w)
            self._wheel(frame, button)
            icon.bind("<Enter>", lambda e: self._preview_enter(r, side))
            icon.bind("<Leave>", self._preview_leave)
            icon.bind("<Button-1>", lambda e: self.show_preview(r, side))
            icon.bind("<ButtonRelease-1>", self._on_preview_release)
            icon.bind("<MouseWheel>", lambda e: self._on_icon_wheel(e, r, side))
            icon.bind("<Shift-MouseWheel>", self._on_shift_wheel)
            for widget in (frame, button, icon):
                widget.bind("<Button-3>",
                            lambda e: self._popup(self.row_menu(r), e))
            return TextCell(frame, button, icon)

        # -- values -------------------------------------------------------
        def cell(self, r: int, k: int):
            return self.cells[r][k]

        def value(self, r: int, k: int) -> str:
            return self.cells[r][k].get()

        def set_value(self, r: int, k: int, text: str) -> None:
            self.cells[r][k].var.set(text)

        def grid_values(self) -> list[list[str]]:
            return [[entry.get() for entry in row] for row in self.cells]

        def row_in_use(self, r: int) -> bool:
            return any(entry.get().strip() for entry in self.cells[r])

        def _column_in_use(self, k: int) -> bool:
            return any(row[k].get().strip() for row in self.cells)

        def ensure_blank(self) -> None:
            """Keep one blank row and one blank column at the end."""
            if self.row_in_use(self.n_rows - 1):
                self._add_row()
                self.schedule_refresh()
            if self._column_in_use(self.n_cols - 1):
                self._add_column()
                self.schedule_refresh()

        def commit(self) -> None:
            """The user has left a cell (never called while they are typing in it)."""
            if self.winfo_exists():
                self.ensure_blank()

        def on_click(self, event) -> None:
            """A click anywhere else leaves the cell, even on a widget that doesn't
            take the focus, such as a label or a Copy button."""
            try:
                focus = self.focus_get()
            except KeyError:
                focus = None
            if event.widget is not focus:
                self.commit()

        def delete_row(self, r: int) -> None:
            if not 0 < r < self.n_rows:
                return
            grid = self.grid_values()
            del grid[r]
            self._load(grid)
            self.app.status.config(text=f"Deleted row {r}.")

        def delete_column(self, k: int) -> None:
            if not 0 <= k < self.n_cols:
                return
            grid = self.grid_values()
            for row in grid:
                del row[k]
            self._load(grid)
            self.app.status.config(text=f"Deleted column Rep{k + 1}.")

        def _load(self, grid) -> None:
            """Put `grid` in the table, adding or removing cells to fit it."""
            self.close_preview()
            self._loading = True
            try:
                rows = max(self.MIN_ROWS, len(grid))
                cols = max([self.MIN_COLS] + [len(row) for row in grid])
                while self.n_cols > cols:
                    self._remove_column()
                while self.n_cols < cols:
                    self._add_column()
                while self.n_rows > rows:
                    self._remove_row()
                while self.n_rows < rows:
                    self._add_row()
                for r in range(rows):
                    for k in range(cols):
                        row = grid[r] if r < len(grid) else []
                        self.set_value(r, k, row[k] if k < len(row) else "")
            finally:
                self._loading = False
            self.ensure_blank()
            self.refresh()

        # -- keyboard, paste and menus ------------------------------------
        def _move(self, entry, where: str):
            self.ensure_blank()     # first, so there is a new cell to move into
            r, k = entry.pos
            if where == "next":
                r, k = (r, k + 1) if k + 1 < self.n_cols else (r + 1, 0)
            elif where == "previous":
                r, k = (r, k - 1) if k > 0 else (r - 1, self.n_cols - 1)
            else:
                r += 1 if where == "down" else -1
            if 0 <= r < self.n_rows:
                self.focus_cell(r, k)
            return "break"

        def focus_cell(self, r: int, k: int) -> None:
            entry = self.cells[r][k]
            self.see(r, k)
            entry.focus_set()
            entry.selection_range(0, "end")
            entry.icursor("end")

        def _paste(self, entry):
            try:
                text = self.clipboard_get()
            except tk.TclError:
                return "break"
            # A cell copied in Excel ends with a newline.
            body = text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
            # Tested before stripping: a leading tab or newline is an empty first cell.
            if "\t" not in body and "\n" not in body:
                if entry.selection_present():
                    entry.delete("sel.first", "sel.last")
                entry.insert("insert", body.strip())
                return "break"
            # Several cells: fill right and down from this one.
            r0, k0 = entry.pos
            for dr, line in enumerate(body.split("\n")):
                for dk, value in enumerate(line.split("\t")):
                    while r0 + dr >= self.n_rows:
                        self._add_row()
                    while k0 + dk >= self.n_cols:
                        self._add_column()
                    self.set_value(r0 + dr, k0 + dk, value.strip())
            self.ensure_blank()
            return "break"

        def _new_menu(self):
            if self.menu is not None:
                self.menu.destroy()
            self.menu = tk.Menu(self, tearoff=0)
            return self.menu

        def cell_menu(self, r: int, k: int):
            """Right-click menu of a Rep cell."""
            menu = self._new_menu()
            menu.add_command(label=f"Delete row {r}",
                             state="normal" if r else "disabled",
                             command=lambda: self.delete_row(r))
            menu.add_command(label=f"Delete column Rep{k + 1}",
                             command=lambda: self.delete_column(k))
            return menu

        def row_menu(self, r: int):
            """Right-click menu of a text cell; row 0 has none."""
            if r == 0:
                return None
            menu = self._new_menu()
            menu.add_command(label=f"Delete row {r}",
                             command=lambda: self.delete_row(r))
            return menu

        def _popup(self, menu, event):
            self.on_click(event)    # "break" below would skip the window's binding
            if menu is not None:
                self.close_preview()
                menu.tk_popup(event.x_root, event.y_root)
            return "break"

        # -- scrolling ----------------------------------------------------
        def _set_regions(self):
            width = max(self.n_cols * self.rep_w, self.body.winfo_width())
            height = max(len(self.cells) * self.row_h, self.body.winfo_height())
            self.body.config(scrollregion=(0, 0, width, height))
            self.head.config(scrollregion=(0, 0, width, self.row_h))
            fixed_w = self.num_w + 2 * self.text_w
            self.left.config(scrollregion=(0, 0, fixed_w, height))

        def _yview(self, *args):
            self.body.yview(*args)
            self.left.yview_moveto(self.body.yview()[0])

        def _xview(self, *args):
            self.body.xview(*args)
            self.head.xview_moveto(self.body.xview()[0])

        def _on_wheel(self, event):
            self._yview("scroll", -1 if event.delta > 0 else 1, "units")
            return "break"

        def _on_shift_wheel(self, event):
            self._xview("scroll", -1 if event.delta > 0 else 1, "units")
            return "break"

        def see(self, r: int, k: int) -> None:
            """Scroll so that Rep cell (r, k) is in view."""
            self.update_idletasks()
            self._set_regions()
            for start, size, visible, total, view, scroll in (
                    (r * self.row_h, self.row_h, self.body.winfo_height(),
                     max(len(self.cells) * self.row_h, self.body.winfo_height()),
                     self.body.yview, self._yview),
                    (k * self.rep_w, self.rep_w, self.body.winfo_width(),
                     max(self.n_cols * self.rep_w, self.body.winfo_width()),
                     self.body.xview, self._xview)):
                if visible <= 1:
                    continue        # not on screen yet
                first = view()[0] * total
                if start < first:
                    scroll("moveto", start / total)
                elif start + size > first + visible:
                    scroll("moveto", min(start, start + size - visible) / total)

        # -- rows as routines ---------------------------------------------
        def _match_options(self) -> dict:
            app = self.app
            return dict(match_case=app.case_var.get(), whole_word=app.word_var.get(),
                        include_comments=app.comments_var.get())

        def compute_rows(self, rows):
            """Work out each row's routine from the live input and cells. Returns
            (base, results): base is the original's Conversion, or None when there
            is no valid conversion; results maps a row to (Conversion, "") or to
            (None, reason it must not be copied)."""
            text = self.app.input_pane.get()

            def converted(source):
                try:
                    return convert(source), ""
                except ConversionError as exc:
                    return None, str(exc)
                except Exception as exc:            # noqa: BLE001 - as do_convert
                    return None, f"{type(exc).__name__}: {exc}"

            base, _ = converted(text)
            if base is None or not base.output:
                return None, {r: (None, "the input has no valid conversion")
                              for r in rows}
            values = self.grid_values()
            results = {}
            for r in rows:
                if r == 0:
                    results[r] = (base, "")
                    continue
                new_text, _ = batch_replace(text, values[0], values[r],
                                            **self._match_options())
                result, why = converted(new_text)
                if result is None:
                    reason = f"the replaced text does not convert ({why})"
                elif result.kind != base.kind:
                    reason = (f"the replaced text reads as {result.kind or 'empty'}, "
                              f"not {base.kind}")
                elif result.rung_count != base.rung_count:
                    reason = (f"the replaced text has {result.rung_count} rung(s), "
                              f"the original {base.rung_count}")
                else:
                    reason = ""
                results[r] = (None if reason else result, reason)
            return base, results

        def _cautions(self, base, results, named: bool) -> list[str]:
            """What to check after a copy. `named` adds the row numbers."""
            text = self.app.input_pane.get()
            values = self.grid_values()
            statuses = batch_status(text, values[0], **self._match_options())

            def where(rows):
                if not named:
                    return ""
                return (f" in row{'' if len(rows) == 1 else 's'} "
                        + ", ".join(map(str, rows)))

            out = []
            for k, status in enumerate(statuses):
                name = f"Rep{k + 1}"
                if status == BATCH_BLANK:
                    ignored = [r for r in results if r and values[r][k].strip()]
                    if ignored:
                        out.append(f"{name} ignored{where(ignored)} (row 0 is blank)")
                    continue
                blank = [r for r in results if r and not values[r][k].strip()]
                if blank:
                    out.append(f"{name} blank{where(blank)} (original kept)")
                if status == BATCH_MISSING:
                    out.append(f"{name} row 0 text not found")
                elif status == BATCH_DUPLICATE:
                    out.append(f"{name} replaces nothing (same as an earlier column)")
                elif status == BATCH_SHADOWED:
                    out.append(f"{name} replaces nothing (another column's match "
                               f"covers it)")
            new: dict[str, list[int]] = {}
            for r, (result, _) in results.items():
                for warning in result.warnings:
                    if warning not in base.warnings:
                        new.setdefault(warning, []).append(r)
            for warning, rows in new.items():
                out.append(f"warning{where(rows)}: {warning}")
            return out

        def _finish_copy(self, value: str, what: str, cautions: list[str]):
            self.app._to_clipboard(value, what)
            if value and cautions:
                self.app.status.config(text=self.app.status.cget("text")
                                       + "  Check: " + "; ".join(cautions) + ".")

        def copy_row(self, r: int, side: str) -> bool:
            """A text cell's Copy button: that routine as one line."""
            self.ensure_blank()
            if r >= self.n_rows or (r and not self.row_in_use(r)):
                return False
            base, results = self.compute_rows([r])
            result, reason = results[r]
            if result is None:
                self.app.status.config(text=f"Row {r} not copied: {reason}.")
                return False
            value, kind = ((result.input_single, result.kind) if side == "input"
                           else (result.output, result.output_kind))
            self._finish_copy(value, f"row {r} ({kind})",
                              self._cautions(base, results, named=False))
            return True

        def copy_all(self, side: str) -> bool:
            """Copy Input All / Copy Output All: every routine in use, row 0 first,
            as one line. Either all of them or nothing."""
            self.ensure_blank()
            rows = [r for r in range(self.n_rows) if r == 0 or self.row_in_use(r)]
            base, results = self.compute_rows(rows)
            title = f"Copy {side.title()} All"
            if base is None:
                self.app.status.config(
                    text=f"{title} copied nothing: the input has no valid conversion.")
                return False
            failed: dict[str, list[int]] = {}       # reason -> rows, to stay short
            for r, (result, why) in results.items():
                if result is None:
                    failed.setdefault(why, []).append(r)
            if failed:
                reasons = "; ".join(
                    f"row{'' if len(bad) == 1 else 's'} {', '.join(map(str, bad))}: {why}"
                    for why, bad in failed.items())
                self.app.status.config(text=f"{title} copied nothing. {reasons}.")
                return False
            done = [results[r][0] for r in rows]
            kind = base.kind if side == "input" else base.output_kind
            pieces = [c.input_single if side == "input" else c.output for c in done]
            # Joined as convert() joins rungs. In ASCII every rung after the first
            # starts with SOR, and that includes each later routine's first rung.
            if kind == "ASCII":
                value = " ".join(pieces[:1] + ["SOR " + p for p in pieces[1:]])
            else:
                value = "".join(pieces)
            rungs = sum(c.rung_count for c in done)
            # convert() drops one trailing empty rung. Give it a spare one to drop,
            # or a last routine that ends in an empty rung would seem to lose it.
            spare = " SOR EOR" if kind == "ASCII" else ";"
            try:
                check = convert(value + spare)
                reads_back = check.kind == kind and check.rung_count == rungs
            except Exception:                       # noqa: BLE001 - refuse instead
                reads_back = False
            if not reads_back:
                self.app.status.config(
                    text=f"{title} copied nothing: the joined text would not read "
                         f"back as {rungs} rung(s) of {kind}.")
                return False
            self._finish_copy(
                value,
                f"all {side}: {len(rows)} routine{'' if len(rows) == 1 else 's'}, "
                f"{rungs} rung(s), {kind}",
                self._cautions(base, results, named=True))
            return True

        # -- colours, headings and button states --------------------------
        def schedule_refresh(self) -> None:
            """Refresh shortly, so typing doesn't rescan the input on every key."""
            if self._refresh_job is not None:
                self.after_cancel(self._refresh_job)
            self._refresh_job = self.after(self.REFRESH_MS, self.refresh)

        def refresh(self) -> None:
            if self._refresh_job is not None:
                self.after_cancel(self._refresh_job)
                self._refresh_job = None
            if not self.app.batch_var.get():
                return              # hidden; showing the table refreshes it
            text = self.app.input_pane.get()
            values = self.grid_values()
            finds = values[0]
            statuses = batch_status(text, finds, **self._match_options())
            used = [self.row_in_use(r) for r in range(self.n_rows)]
            for r, row in enumerate(self.cells):
                for k, entry in enumerate(row):
                    colour, hint = "white", ""
                    find = finds[k].strip()
                    if r == 0:
                        status = statuses[k]
                        if status == BATCH_FOUND:
                            colour = FOUND_BG
                        elif status != BATCH_BLANK:
                            colour, hint = WARN_BG, BATCH_HINTS[status]
                        elif any(values[n][k].strip() for n in range(1, self.n_rows)):
                            colour = WARN_BG
                            hint = "Row 0 is blank, so this column replaces nothing."
                    elif find and used[r] and not values[r][k].strip():
                        colour = WARN_BG
                        hint = f"Blank: this routine keeps the original, {find}"
                    entry.config(bg=colour)
                    if entry.hint.text != hint:
                        entry.hint.hide()
                        entry.hint.text = hint

            reverse = self.app.output_label.cget("text") == "Neutral"
            names = ("ASCII", "Neutral") if reverse else ("Neutral", "ASCII")
            for heading, name in zip(self.side_headings, names):
                heading.config(text=name)

            valid = bool(self.app.current_output)
            for r, pair in enumerate(self.text_cells):
                for cell in pair:
                    cell.set_enabled(valid and (r == 0 or used[r]))
            for button in (self.copy_input_all_button, self.copy_output_all_button):
                button.state(["!disabled"] if valid else ["disabled"])

            # An open preview must not go on showing an old result.
            if self.preview_key is not None:
                r, side = self.preview_key
                if (not self.text_cells[r][self.SIDES.index(side)].enabled
                        or self._content(r, side) != self._preview_content):
                    self.close_preview()

        # -- preview popup ------------------------------------------------
        def _content(self, r: int, side: str):
            """(kind, lines, reason): what the preview of a text cell shows."""
            _, results = self.compute_rows([r])
            result, reason = results[r]
            if result is None:
                return None, (), reason
            if side == "input":
                return result.kind, tuple(result.input_lines), ""
            return result.output_kind, tuple(result.output_lines), ""

        def _cancel_jobs(self):
            for name in ("_open_job", "_close_job"):
                job = getattr(self, name)
                if job is not None:
                    self.after_cancel(job)
                    setattr(self, name, None)

        def _preview_enter(self, r: int, side: str):
            self._cancel_jobs()
            if self.preview_key != (r, side):
                self._open_job = self.after(self.PREVIEW_OPEN_MS,
                                            lambda: self.show_preview(r, side))

        def _preview_stay(self, _event=None):
            self._cancel_jobs()

        def _preview_leave(self, event=None):
            """Close shortly after the pointer leaves both the icon and the popup."""
            self._cancel_jobs()
            # A held button is a drag, from the icon or the popup's scrollbar. The
            # release decides.
            if event is not None and isinstance(event.state, int) and event.state & 0x100:
                return
            self._close_job = self.after(self.PREVIEW_CLOSE_MS, self.close_preview)

        def _on_preview_release(self, event):
            under = self.winfo_containing(event.x_root, event.y_root)
            if under is not None and self.preview_key is not None:
                r, side = self.preview_key
                if (under is self.text_cells[r][self.SIDES.index(side)].icon
                        or str(under).startswith(str(self.preview))):
                    return
            self._preview_leave()

        def _on_icon_wheel(self, event, r, side):
            if self.preview_key == (r, side):
                self.preview_pane.text.yview_scroll(-3 if event.delta > 0 else 3, "units")
                return "break"
            return self._on_wheel(event)

        def _build_preview(self):
            win = tk.Toplevel(self)
            win.withdraw()
            win.wm_overrideredirect(True)
            frame = tk.Frame(win, borderwidth=1, relief="solid", bg="white")
            frame.pack(fill="both", expand=True)
            pane = RungPane(frame, editable=False)
            pane.set_wrap(True)
            pane.text.config(takefocus=0)
            pane.text.bind("<Button-1>", lambda e: "break")     # never takes focus
            pane.gutter.bind("<MouseWheel>", lambda e: pane.text.yview_scroll(
                -3 if e.delta > 0 else 3, "units"))
            message = tk.Label(frame, bg=WARN_BG, fg=WARN_FG, justify="left",
                               anchor="nw", padx=8, pady=6, wraplength=420)
            # Bindings on a Toplevel also fire for everything inside it.
            win.bind("<Enter>", self._preview_stay)
            win.bind("<Leave>", self._preview_leave)
            win.bind("<ButtonRelease-1>", self._on_preview_release)
            self.preview, self.preview_pane, self.preview_message = win, pane, message

        def show_preview(self, r: int, side: str) -> None:
            self._cancel_jobs()
            if (r >= self.n_rows or not self.winfo_ismapped()
                    or not self.text_cells[r][self.SIDES.index(side)].enabled):
                return
            content = self._content(r, side)
            if self.preview is None:
                self._build_preview()
            elif self.preview_key == (r, side) and content == self._preview_content:
                return
            win, pane, message = self.preview, self.preview_pane, self.preview_message
            self.preview_key, self._preview_content = (r, side), content
            kind, lines, reason = content
            icon = self.text_cells[r][self.SIDES.index(side)].icon
            left, top, right, bottom = work_area(icon)
            max_w, max_h = int((right - left) * 0.6), int((bottom - top) * 0.7)
            win.withdraw()
            if reason:
                pane.pack_forget()
                message.config(text=f"Row {r} cannot be copied: {reason}.")
                message.pack(fill="both", expand=True)
                win.update_idletasks()
                width, height = win.winfo_reqwidth(), win.winfo_reqheight()
            else:
                message.pack_forget()
                pane.pack(fill="both", expand=True)
                body = "\n".join(lines)
                pane.configure_syntax(self.app.syntax_colors)
                pane.set(body)
                pane.apply_spans(highlight_spans(body, kind))
                pane.text.yview_moveto(0)
                font = tkfont.Font(font=MONO)
                # Gutter and scrollbar, then the longest line and a little room.
                extra = 46 + pane.vbar.winfo_reqwidth() + 12
                shown = [x.expandtabs() for x in body.split("\n")]
                widths = [font.measure(x) for x in shown]
                width = max(260, min(max_w, extra + max(widths)))
                # The height is worked out, not read from the widget: it has no
                # width until the window has been shown, and counting a long
                # routine's pixels takes seconds.
                room = width - extra + 6            # what is left for text
                cols = max(1, room // font.measure("0"))
                rows = sum(1 if w <= room else wrapped_rows(x, cols)
                           for x, w in zip(shown, widths))
                height = min(max_h, rows * font.metrics("linespace") + 10)
            x = icon.winfo_rootx() + icon.winfo_width() + 4
            if x + width > right:
                x = max(left, icon.winfo_rootx() - width - 4)
            y = max(top, min(icon.winfo_rooty(), bottom - height))
            win.geometry(f"{width}x{height}+{x}+{y}")
            win.deiconify()
            win.lift()

        def close_preview(self) -> None:
            self._cancel_jobs()
            self.preview_key = self._preview_content = None
            if self.preview is not None and self.preview.winfo_exists():
                self.preview.withdraw()

    class App(ttk.Frame):
        def __init__(self, master):
            super().__init__(master, padding=6)
            self.pack(fill="both", expand=True)

            self.current_output = ""            # single-line, Studio-safe
            self.current_input_single = ""       # single-line form of the input
            self.last_error: str | None = None   # set when a conversion raised
            self.current_input_lines: list[str] = []
            self.current_output_lines: list[str] = []   # display form, with comments
            self.current_neutral_lines: list[str] = []  # for a .shs, one per rung
            self.current_comments: list[str | None] = []
            self.current_warnings: list[str] = []
            self._convert_job = None
            self._suppress = False
            self.drop_target: DropTarget | None = None
            self.problem_dialog = None
            self._problems_seen: set = set()

            self.wrap_var = tk.BooleanVar(value=True)
            self.sync_var = tk.BooleanVar(value=True)
            self.case_var = tk.BooleanVar(value=False)
            self.word_var = tk.BooleanVar(value=False)
            self.comments_var = tk.BooleanVar(value=False)   # Include comments
            self.hilite_var = tk.BooleanVar(value=True)
            self.batch_var = tk.BooleanVar(value=False)      # Batch Replace
            self.batch_fraction = 0.5    # the table's share of the panes' height
            self.find_var = tk.StringVar()
            self.repl_var = tk.StringVar()
            self.find_history: list[str] = []
            self.repl_history: list[str] = []
            self.syntax_colors = load_syntax_colors()

            self._build_toolbar()
            self._build_findbar()
            self._build_optionsbar()
            self._build_panes()
            self._build_status()
            self._build_menu(master)
            # The match options also decide what the Batch Replace table finds.
            for var in (self.case_var, self.word_var, self.comments_var):
                var.trace_add("write", lambda *a: self.batch_table.schedule_refresh())
            for button in ("<Button-1>", "<Button-3>"):
                master.bind_all(button, self._on_any_click, add="+")

            self.input_pane.configure_syntax(self.syntax_colors)
            self.output_pane.configure_syntax(self.syntax_colors)
            self.apply_wrap()      # wrap_var defaults on; match the widgets to it

            self.input_pane.partner = self.output_pane
            self.output_pane.partner = self.input_pane
            self.input_pane.sync_scroll = self.sync_var
            self.output_pane.sync_scroll = self.sync_var

            master.bind("<Control-f>", lambda e: self.toggle_find(True))
            # Shift is named so that Caps Lock + Ctrl+F (keysym "F") isn't taken
            # for this.
            master.bind("<Control-Shift-F>", lambda e: (self.find_selection(), "break")[1])
            master.bind("<Control-h>", lambda e: self.toggle_find(True))
            master.bind("<Escape>", lambda e: self.toggle_find(False))
            master.bind("<Control-Alt-t>", lambda e: self.run_selftest())
            self._build_shortcuts(master)
            self.input_pane.text.focus_set()
            # The top-level window's handle only exists once Tk has mapped it.
            top = self.winfo_toplevel()
            top.bind("<Map>", lambda e: e.widget is top and self._enable_drop(), add="+")
            # The popup has no frame of its own, so it wouldn't minimise with us.
            top.bind("<Unmap>", lambda e: e.widget is top
                     and self.batch_table.close_preview(), add="+")
            self.bind("<Destroy>", lambda e: e.widget is self and self.drop_target
                      and self.drop_target.revoke())

        def _build_shortcuts(self, master):
            """Office-style Alt accelerators, matching the underlined button letters."""
            for key, command in (
                ("c", self.copy_output),
                ("t", self.copy_input),
                ("s", self.swap),
                ("f", self.format_input),
                ("a", self.replace_all),
                ("r", self.replace_one),
                ("d", self.find_next),
                ("w", self.toggle_wrap),
            ):
                for variant in (key, key.upper()):
                    master.bind_all(
                        f"<Alt-{variant}>",
                        lambda _e, c=command: (c(), "break")[1],
                    )

        # -- construction -------------------------------------------------
        def _build_toolbar(self):
            bar = ttk.Frame(self)
            bar.pack(fill="x", pady=(0, 4))
            self.toolbar = bar
            ttk.Button(bar, text="Load file…", command=self.load_file).pack(side="left")
            ttk.Button(bar, text="Save output…", command=self.save_file).pack(side="left", padx=(4, 0))
            ttk.Button(bar, text="Save .shs for Studio…",
                       command=self.save_shs).pack(side="left", padx=(4, 0))
            ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=6)
            # underline= marks the Alt accelerator letter, Office-style.
            ttk.Button(bar, text="Copy output (Studio-safe, 1 line)", underline=0,
                       command=self.copy_output).pack(side="left")
            ttk.Button(bar, text="Copy input (1 line)", underline=9,
                       command=self.copy_input).pack(side="left", padx=(4, 0))
            ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=6)
            ttk.Button(bar, text="⇄ Swap", underline=2,
                       command=self.swap).pack(side="left")
            ttk.Button(bar, text="Format rungs", underline=0,
                       command=self.format_input).pack(side="left", padx=(4, 0))
            ttk.Button(bar, text="Clear", command=self.clear).pack(side="left", padx=(4, 0))
            ttk.Button(bar, text="Find & Replace",
                       command=lambda: self.toggle_find()).pack(side="right")

        def _build_optionsbar(self):
            """Third row: every option checkbox. The Find & Replace options sit in
            their own frame, which hides and shows with the find bar."""
            bar = ttk.Frame(self)
            bar.pack(fill="x", pady=(0, 4))
            self.optionsbar = bar
            ttk.Checkbutton(bar, text="Batch Replace", variable=self.batch_var,
                            command=self.toggle_batch).pack(side="left")
            ttk.Checkbutton(bar, text="Word wrap", underline=0, variable=self.wrap_var,
                            command=self.apply_wrap).pack(side="left", padx=(6, 0))
            ttk.Checkbutton(bar, text="Sync scroll", variable=self.sync_var).pack(side="left", padx=(6, 0))

            self.find_options = ttk.Frame(bar)
            self.find_options.pack(side="left")
            ttk.Separator(self.find_options, orient="vertical").pack(side="left", fill="y", padx=8)
            ttk.Checkbutton(self.find_options, text="Highlight all",
                            variable=self.hilite_var,
                            command=self.refresh_find_highlight).pack(side="left")
            ttk.Checkbutton(self.find_options, text="Case-sensitive",
                            variable=self.case_var, command=self.update_match_count).pack(side="left", padx=(6, 0))
            ttk.Checkbutton(self.find_options, text="Whole word",
                            variable=self.word_var, command=self.update_match_count).pack(side="left", padx=(6, 0))
            ttk.Checkbutton(self.find_options, text="Include comments",
                            variable=self.comments_var, command=self.update_match_count).pack(side="left", padx=(6, 0))

        def _build_findbar(self):
            self.findbar = ttk.Frame(self)

            # Excel-style history: Down arrow opens the list (ttk::combobox binds
            # <Down> to Post natively), Up/Down walk it, Return picks.
            ttk.Label(self.findbar, text="Find:").pack(side="left")
            e1 = ttk.Combobox(self.findbar, textvariable=self.find_var, width=24,
                              values=self.find_history)
            e1.pack(side="left", padx=(4, 8))
            e1.bind("<Return>", lambda e: self.find_next())
            self.find_entry = e1
            self.find_combo = e1

            ttk.Label(self.findbar, text="Replace:").pack(side="left")
            e2 = ttk.Combobox(self.findbar, textvariable=self.repl_var, width=24,
                              values=self.repl_history)
            e2.pack(side="left", padx=(4, 4))
            e2.bind("<Return>", lambda e: self.replace_one())
            self.repl_combo = e2

            self.swap_fields_button = ttk.Button(self.findbar, text="↔", width=3,
                                                 command=self.swap_find_replace)
            self.swap_fields_button.pack(side="left", padx=(0, 8))
            self.swap_fields_hint = HoverHint(self.swap_fields_button,
                                              "Swap the Find and Replace text")

            ttk.Button(self.findbar, text="Find next", underline=3,
                       command=self.find_next).pack(side="left")
            ttk.Button(self.findbar, text="Replace", underline=0,
                       command=self.replace_one).pack(side="left", padx=(4, 0))
            ttk.Button(self.findbar, text="Replace all", underline=8,
                       command=self.replace_all).pack(side="left", padx=(4, 0))
            self.match_label = ttk.Label(self.findbar, text="", foreground="#555")
            self.match_label.pack(side="left", padx=(10, 0))
            ttk.Button(self.findbar, text="✕",
                       command=lambda: self.toggle_find(False), width=3).pack(side="right")
            self.find_var.trace_add("write", lambda *a: self.update_match_count())
            ttk.Label(self.findbar, text="(input pane only)",
                      foreground="#777").pack(side="right", padx=(0, 8))

            # Find & Replace is open by default.
            self.findbar.pack(fill="x", pady=(0, 4))
            self.find_visible = True

        def _build_panes(self):
            # The panes above and, when Batch Replace is ticked, its table below.
            # The fixed height stops the children's sizes squeezing the status bar.
            self.vpanes = ttk.PanedWindow(self, orient="vertical", height=100)
            self.vpanes.pack(fill="both", expand=True)
            panes = ttk.PanedWindow(self.vpanes, orient="horizontal")
            self.panes = panes
            self.vpanes.add(panes, weight=1)
            self.batch_table = BatchTable(self.vpanes, self)
            self.vpanes.bind("<Configure>",
                             lambda e: self.after_idle(self._place_batch_sash))
            self.vpanes.bind("<ButtonRelease-1>",
                             lambda e: self._remember_batch_sash())

            left = ttk.Frame(panes)
            head_l = ttk.Frame(left)
            head_l.pack(fill="x")
            ttk.Label(head_l, text="Input", font=("Segoe UI", 9, "bold")).pack(side="left")
            self.detect_label = ttk.Label(head_l, text="—", foreground="#0a6", font=("Segoe UI", 9, "bold"))
            self.detect_label.pack(side="right")
            self.input_pane = RungPane(left, editable=True, on_change=self.on_input_change)
            self.input_pane.pack(fill="both", expand=True, pady=(2, 0))
            panes.add(left, weight=1)

            right = ttk.Frame(panes)
            head_r = ttk.Frame(right)
            head_r.pack(fill="x")
            ttk.Label(head_r, text="Output", font=("Segoe UI", 9, "bold")).pack(side="left")
            self.output_label = ttk.Label(head_r, text="", foreground="#555", font=("Segoe UI", 9, "bold"))
            self.output_label.pack(side="right")
            self.output_pane = RungPane(right, editable=False)
            self.output_pane.pack(fill="both", expand=True, pady=(2, 0))
            panes.add(right, weight=1)

        def _build_status(self):
            self.warn_label = tk.Label(self, text="", bg=WARN_BG, fg=WARN_FG, anchor="w",
                                       padx=8, pady=4, justify="left", wraplength=1100)
            self.status = ttk.Label(self, text="Paste rungs copied from Studio 5000 into the "
                                               "input pane.", foreground="#555")
            self.status.pack(fill="x", pady=(4, 0))
            # A Batch Replace copy can have a lot to say.
            self.status.bind("<Configure>", lambda e: self.status.config(
                wraplength=max(200, e.width - 4)))

        def _build_menu(self, master):
            menubar = tk.Menu(master)
            filemenu = tk.Menu(menubar, tearoff=0)
            filemenu.add_command(label="Load file…", command=self.load_file)
            filemenu.add_command(label="Save output…", command=self.save_file)
            filemenu.add_command(label="Save .shs for Studio…", command=self.save_shs)
            filemenu.add_separator()
            filemenu.add_command(label="Exit", command=master.destroy)
            menubar.add_cascade(label="File", menu=filemenu)

            viewmenu = tk.Menu(menubar, tearoff=0)
            viewmenu.add_command(label="Syntax colours…",
                                 command=self.open_color_settings)
            menubar.add_cascade(label="View", menu=viewmenu)

            helpmenu = tk.Menu(menubar, tearoff=0)
            helpmenu.add_command(label="About", command=self.show_about)
            helpmenu.add_separator()
            helpmenu.add_command(label="Run self-test (dev)\tCtrl+Alt+T",
                                 command=self.run_selftest)
            menubar.add_cascade(label="Help", menu=helpmenu)
            master.config(menu=menubar)

        # -- conversion ---------------------------------------------------
        def on_input_change(self, paste: bool = False):
            if self._suppress:
                return
            if self._convert_job is not None:
                self.after_cancel(self._convert_job)
            delay = 0 if paste else 250
            self._convert_job = self.after(delay, lambda: self.do_convert(reformat=paste))

        def do_convert(self, reformat: bool = False):
            """Convert, and guarantee the panes never keep a stale result.

            Tk swallows exceptions raised inside after() callbacks, so without this
            guard a failed conversion would leave the previous input's output on
            screen -- and in the clipboard -- with no sign anything went wrong.
            """
            self._convert_job = None
            try:
                self._convert_now(reformat)
            except ConversionError as exc:
                self._conversion_failed(str(exc))
            except RecursionError:
                self._conversion_failed(
                    "Input is nested too deeply to convert. This usually means the "
                    "text is not ladder logic."
                )
            except Exception as exc:                       # noqa: BLE001 - backstop
                self._conversion_failed(
                    f"Unexpected {type(exc).__name__} while converting: {exc}"
                )
            self.batch_table.refresh()

        def _conversion_failed(self, message: str):
            """Clear everything a stale result could hide in, then say so loudly."""
            self._reset_output()
            self.last_error = message
            self.detect_label.config(text="Conversion failed", foreground="#c00")
            self.set_warning(message, error=True)
            self.status.config(
                text="Conversion failed — output cleared so nothing stale can be copied."
            )

        def _convert_now(self, reformat: bool = False):
            self.last_error = None
            text = self.input_pane.get()
            result = convert(text)

            if result.kind is None:
                self.detect_label.config(text="—", foreground="#888")
                self._reset_output()
                self.set_warning("")
                self.status.config(text="Paste rungs copied from Studio 5000 into the input pane.")
                return

            if result.kind == "Unrecognized":
                self.detect_label.config(text="Unrecognized", foreground="#c00")
                self._reset_output()
                self.set_warning("Input is neither Neutral text nor ASCII. Expected either "
                                 "'MNEMONIC(operand);' rungs or SOR/EOR tokens.")
                self.status.config(text="No conversion performed.")
                return

            self.detect_label.config(text=f"{result.kind} detected", foreground="#0a6")
            self.output_label.config(text=f"{result.output_kind}")
            self.current_output = result.output
            self.current_input_lines = result.input_lines
            self.current_output_lines = result.output_lines
            self.current_neutral_lines = result.neutral_lines
            self.current_comments = result.comments
            self.current_warnings = result.warnings
            # The copied input is one line with no comments: plain text cannot
            # carry them. Only a saved .shs does.
            self.current_input_single = result.input_single
            output_display = "\n".join(result.output_lines)
            self.output_pane.set(output_display, keep_view=True)

            if reformat:
                self.set_input_text("\n".join(result.input_lines))

            # Highlight from the raw pane text, so the input pane stays correct
            # even mid-edit when it has not been reformatted to one rung per line.
            self.output_pane.apply_spans(
                highlight_spans(output_display, result.output_kind))
            self.input_pane.apply_spans(
                highlight_spans(self.input_pane.get(), result.kind))

            # set_input_text wipes tags, so re-apply the find highlight afterwards.
            self.refresh_find_highlight()

            self.set_warning("  ".join(result.warnings))
            self.status.config(
                text=f"{result.rung_count} rung(s)  •  "
                     f"{result.kind} → {result.output_kind}  •  "
                     f"output is {len(result.output)} chars on a single line"
            )
            self.update_match_count()

        def _reset_output(self):
            self.output_label.config(text="")
            self.output_pane.set("")
            self.output_pane.apply_spans([])
            self.input_pane.apply_spans([])
            self.current_output = ""
            self.current_input_single = ""
            self.current_input_lines = []
            self.current_output_lines = []
            self.current_neutral_lines = []
            self.current_comments = []
            self.current_warnings = []

        def set_input_text(self, value: str):
            self._suppress = True
            try:
                self.input_pane.set(value)
            finally:
                self._suppress = False

        def set_warning(self, msg: str, error: bool = False):
            if msg:
                self.warn_label.config(
                    text=("✖  " if error else "⚠  ") + msg,
                    bg=ERR_BG if error else WARN_BG,
                    fg=ERR_FG if error else WARN_FG,
                )
                self.warn_label.pack(fill="x", pady=(4, 0), before=self.status)
            else:
                self.warn_label.pack_forget()

        # -- commands -----------------------------------------------------
        def format_input(self):
            if self.current_input_lines:
                self.set_input_text("\n".join(self.current_input_lines))
                self.status.config(text="Input reformatted to one rung per line (display only).")
            else:
                self.do_convert(reformat=True)

        def swap(self):
            if not self.current_output:
                return
            # The display form, so the comments come across too.
            self.set_input_text("\n".join(self.current_output_lines))
            self.do_convert(reformat=True)

        def clear(self):
            self.set_input_text("")
            self.do_convert()

        def _to_clipboard(self, value: str, what: str):
            if not value:
                self.status.config(
                    text="Nothing to copy — the last conversion failed, so there is "
                         "no result. Fix the input and try again."
                    if self.last_error else "Nothing to copy."
                )
                return
            self.clipboard_clear()
            self.clipboard_append(value)
            self.update_idletasks()
            self.status.config(
                text=f"Copied {what} to clipboard: {len(value)} chars, single line, "
                     f"no newlines — safe to paste into Studio."
            )

        def copy_output(self):
            self._to_clipboard(self.current_output, "output")

        def copy_input(self):
            self._to_clipboard(self.current_input_single, "input")

        def load_file(self):
            path = filedialog.askopenfilename(
                title="Load rungs",
                filetypes=[("Rungs", "*.shs *.txt *.l5k *.L5K"),
                           ("Studio rung scrap", "*.shs"),
                           ("Text files", "*.txt *.l5k *.L5K"), ("All files", "*.*")],
            )
            if path:
                self.load_path(path)

        def load_path(self, path: str) -> bool:
            """Load rungs from a text file or a Studio rung scrap (.shs)."""
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError as exc:
                messagebox.showerror(APP_TITLE, f"Could not read file:\n{exc}")
                return False
            return self.load_data(data, path)

        def load_data(self, data: bytes, path: str) -> bool:
            """Replace the input pane with a file's contents; path is for messages."""
            notes: list[str] = []
            if is_shs(data):        # by content, not extension
                try:
                    text, notes = shs_pane_text(data)
                except ConversionError as exc:
                    messagebox.showerror(APP_TITLE, f"Could not read {path}:\n{exc}")
                    return False
            else:
                text = data.decode("utf-8-sig", errors="replace")
            self.set_input_text(text)
            self.do_convert(reformat=True)
            if notes and not self.last_error:
                self.set_warning("  ".join(notes + self.current_warnings))
            if is_shs(data) and not self.last_error:
                n_comments = sum(c is not None for c in self.current_comments)
                self.status.config(
                    text=f"Loaded {len(self.current_neutral_lines)} rung(s) and "
                         f"{n_comments} comment(s) from {path}")
            else:
                self.status.config(text=f"Loaded {path}")
            return True

        def _enable_drop(self):
            """Accept rungs dragged from Studio, and files dragged from Explorer."""
            if sys.platform != "win32" or self.drop_target is not None:
                return
            try:
                self.drop_target = DropTarget(self.winfo_toplevel().winfo_id())
            except (OSError, AttributeError):
                self.drop_target = None     # no drag and drop; everything else works
                return
            self._poll_drops()

        def _poll_drops(self):
            """Pick up drops from Tk's own event loop (see DropTarget for why)."""
            target = self.drop_target
            if target is None or not target.hwnd:
                return
            while target.pending:
                self.handle_drop(*target.pending.popleft())
            self.after(DROP_POLL_MS, self._poll_drops)

        def handle_drop(self, files: list[str], data: bytes | None, text: str | None):
            """Something was dropped on the window: load it like Load file."""
            if files:
                name = os.path.basename(files[0])
                if data is None:
                    messagebox.showerror(APP_TITLE, f"Could not read the dropped file "
                                                    f"{files[0]}.")
                    return
                if self.load_data(data, f"the dropped file {name}") and len(files) > 1:
                    self.status.config(text=self.status.cget("text")
                                       + f" (the first of {len(files)} dropped files)")
            elif text:
                self.set_input_text(text)
                self.do_convert(reformat=True)
                if not self.last_error:
                    self.status.config(text="Loaded dropped text. It had no comments; drag "
                                            "rungs from Studio itself to keep them.")

        # -- problem reports ------------------------------------------------
        def show_problem(self, title: str, lines: list[str], details: str,
                         saved: str | None):
            """A non-modal report: what went wrong in words, then the details,
            which can be copied for whoever is helping."""
            win = tk.Toplevel(self)
            win.title(f"{APP_TITLE} - {title}")
            win.transient(self.winfo_toplevel())
            body = ttk.Frame(win, padding=12)
            body.pack(fill="both", expand=True)
            for line in lines:
                ttk.Label(body, text=line, wraplength=620, justify="left").pack(
                    anchor="w", pady=(0, 6))
            ttk.Label(body, text=f"Saved in: {saved}" if saved else
                      "The details could not be saved to a file; copy them instead.",
                      wraplength=620, justify="left").pack(anchor="w", pady=(0, 6))
            box = tk.Text(body, height=14, width=96, font=MONO, wrap="none")
            box.insert("1.0", details)
            box.configure(state="disabled")
            box.pack(fill="both", expand=True)
            buttons = ttk.Frame(body)
            buttons.pack(fill="x", pady=(8, 0))

            def copy():
                win.clipboard_clear()
                win.clipboard_append(details)
                copy_btn.configure(text="Copied")

            copy_btn = ttk.Button(buttons, text="Copy details", command=copy)
            copy_btn.pack(side="left")
            if saved:
                ttk.Button(buttons, text="Open folder",
                           command=lambda: os.startfile(os.path.dirname(saved))).pack(
                    side="left", padx=(6, 0))
            ttk.Button(buttons, text="Close", command=win.destroy).pack(side="right")
            self.problem_dialog = win
            return win

        def report_callback_error(self, exc, value, tb):
            """Tk calls this for an error inside any GUI action (as
            root.report_callback_exception). The app keeps running."""
            import traceback

            details = "".join(traceback.format_exception(exc, value, tb))
            saved = log_error(details)
            try:
                frames = traceback.extract_tb(tb)
                last = frames[-1] if frames else None
                key = (exc.__name__, last.filename, last.lineno) if last else (exc.__name__,)
                dialog_open = (self.problem_dialog is not None
                               and self.problem_dialog.winfo_exists())
                if key in self._problems_seen or dialog_open:
                    return          # logged; don't stack up dialogs for a repeat
                self._problems_seen.add(key)
                lines = ["Something went wrong, but the converter is still running. "
                         "The last thing you did may not have finished.",
                         f"What went wrong: {exc.__name__}: {value}"]
                if last:
                    lines.append(f"Where: {last.name}(), {os.path.basename(last.filename)} "
                                 f"line {last.lineno}")
                self.show_problem("Error", lines, details, saved)
            except Exception:
                messagebox.showerror(APP_TITLE, details[-1500:])

        def show_crash_reports(self, reports: list[tuple[str, str]]):
            """Tell the user that the last run crashed, and why."""
            if not reports:
                return None
            saved, text = reports[-1]
            when = os.path.splitext(os.path.basename(saved))[0].replace("Crash report ", "")
            lines = [f"The converter closed unexpectedly the last time it ran ({when}).",
                     f"What went wrong: {crash_summary(text)}",
                     "If you report it, send the file below and say what you were doing "
                     "at the time, for example dragging rungs from Studio."]
            if len(reports) > 1:
                lines.append(f"{len(reports) - 1} more crash report(s) are in the same folder.")
            return self.show_problem("Crash report", lines, text, saved)

        def save_file(self):
            if not self.current_output:
                messagebox.showinfo(APP_TITLE, "There is no output to save.")
                return
            path = filedialog.asksaveasfilename(
                title="Save output (single line, Studio-safe)",
                defaultextension=".txt",
                filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
            )
            if not path:
                return
            try:
                # Written with no trailing newline: a trailing newline would be
                # selected along with the text and become an empty rung on paste.
                with open(path, "w", encoding="utf-8", newline="") as fh:
                    fh.write(self.current_output)
            except OSError as exc:
                messagebox.showerror(APP_TITLE, f"Could not write file:\n{exc}")
                return
            self.status.config(text=f"Saved single-line output to {path}")

        def save_shs(self):
            if not self.current_neutral_lines:
                messagebox.showinfo(APP_TITLE, "There are no rungs to save.")
                return
            path = filedialog.asksaveasfilename(
                title="Save rungs and comments for Studio (.shs)",
                defaultextension=".shs", initialfile="Converted rungs.shs",
                filetypes=[("Studio rung scrap", "*.shs"), ("All files", "*.*")],
            )
            if path:
                self.save_shs_to(path)

        def save_shs_to(self, path: str) -> bool:
            """Write the rungs, in Neutral form, with their comments as a scrap file
            that can be dragged into a Studio routine."""
            try:
                data = build_shs(self.current_neutral_lines, self.current_comments)
                with open(path, "wb") as fh:
                    fh.write(data)
            except ConversionError as exc:
                messagebox.showerror(APP_TITLE, str(exc))
                return False
            except OSError as exc:
                messagebox.showerror(APP_TITLE, f"Could not write file:\n{exc}")
                return False
            n_comments = sum(c is not None for c in self.current_comments)
            self.status.config(
                text=f"Saved {len(self.current_neutral_lines)} rung(s) and {n_comments} "
                     f"comment(s) to {path} — drag the file into a routine in Studio.")
            return True

        def apply_wrap(self):
            self.input_pane.set_wrap(self.wrap_var.get())
            self.output_pane.set_wrap(self.wrap_var.get())

        def toggle_wrap(self):
            self.wrap_var.set(not self.wrap_var.get())
            self.apply_wrap()
            self.status.config(
                text=f"Word wrap {'on' if self.wrap_var.get() else 'off'}."
            )

        # -- syntax colours -------------------------------------------------
        def _apply_syntax_colors(self, persist: bool = True):
            self.input_pane.configure_syntax(self.syntax_colors)
            self.output_pane.configure_syntax(self.syntax_colors)
            if persist and not save_syntax_colors(self.syntax_colors):
                self.status.config(
                    text=f"Colours applied, but could not be saved to "
                         f"{settings_path()}")

        def open_color_settings(self):
            win = tk.Toplevel(self)
            win.title("Syntax colours")
            win.transient(self.winfo_toplevel())
            win.resizable(False, False)

            body = ttk.Frame(win, padding=14)
            body.pack(fill="both", expand=True)
            ttk.Label(
                body,
                text="Tags and ordinary operands use the pane's normal text colour.",
                foreground="#555",
            ).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 12))

            swatches = {}

            def choose(category):
                initial = self.syntax_colors[category]
                _rgb, picked = colorchooser.askcolor(
                    color=initial, parent=win,
                    title=f"{SYNTAX_LABELS[category]} colour")
                if picked:
                    self.syntax_colors[category] = picked
                    swatches[category].config(background=picked)
                    hex_vars[category].set(picked)
                    self._apply_syntax_colors()

            def commit_hex(category):
                value = hex_vars[category].get().strip()
                if not value.startswith("#"):
                    value = "#" + value
                if HEX_COLOR.match(value):
                    self.syntax_colors[category] = value
                    swatches[category].config(background=value)
                    hex_vars[category].set(value)
                    self._apply_syntax_colors()
                else:
                    hex_vars[category].set(self.syntax_colors[category])

            hex_vars = {}
            for row, category in enumerate(SYNTAX_CATEGORIES, start=1):
                color = self.syntax_colors[category]
                sw = tk.Label(body, background=color, width=4, relief="solid",
                              borderwidth=1, cursor="hand2")
                sw.grid(row=row, column=0, padx=(0, 10), pady=4, sticky="ns")
                sw.bind("<Button-1>", lambda _e, c=category: choose(c))
                swatches[category] = sw

                ttk.Label(body, text=SYNTAX_LABELS[category]).grid(
                    row=row, column=1, sticky="w", pady=4)
                ttk.Label(body, text=SYNTAX_HINTS[category], foreground="#777",
                          font=("Consolas", 9)).grid(
                    row=row, column=2, sticky="w", padx=(14, 14), pady=4)

                var = tk.StringVar(value=color)
                hex_vars[category] = var
                entry = ttk.Entry(body, textvariable=var, width=10,
                                  font=("Consolas", 9))
                entry.grid(row=row, column=3, pady=4)
                entry.bind("<Return>", lambda _e, c=category: commit_hex(c))
                entry.bind("<FocusOut>", lambda _e, c=category: commit_hex(c))

            def reset():
                self.syntax_colors = dict(DEFAULT_SYNTAX_COLORS)
                for category in SYNTAX_CATEGORIES:
                    swatches[category].config(
                        background=self.syntax_colors[category])
                    hex_vars[category].set(self.syntax_colors[category])
                self._apply_syntax_colors()

            buttons = ttk.Frame(body)
            buttons.grid(row=len(SYNTAX_CATEGORIES) + 1, column=0, columnspan=4,
                         sticky="ew", pady=(14, 0))
            ttk.Button(buttons, text="Reset to defaults",
                       command=reset).pack(side="left")
            ttk.Button(buttons, text="Close",
                       command=win.destroy).pack(side="right")

            win.bind("<Escape>", lambda _e: win.destroy())
            win.update_idletasks()
            root = self.winfo_toplevel()
            win.geometry(f"+{root.winfo_rootx() + 90}+{root.winfo_rooty() + 90}")
            return win

        def about_text(self) -> str:
            return (
                f"{APP_TITLE}\nVersion {__version__}\n\n"
                "Converts Rockwell Studio 5000 ladder rungs between Neutral text and "
                "ASCII, in both directions.\n\n"
                "Copy and Save always emit a single line with no newlines, because "
                "Studio turns every newline in pasted ASCII into a rung break.\n\n"
                f"Known instruction set: {len(INSTRUCTION_SET)} mnemonics — "
                f"{len(KNOWN_INSTRUCTIONS)} from 1756-RM014E-EN-P pp. 211-222, plus the "
                f"{len(V36_MNEMONIC_UPDATES)} renamed in Logix Designer v36"
                + (f", plus {len(AOI_INSTRUCTIONS)} user AOI(s)." if AOI_INSTRUCTIONS else ".")
            )

        def show_about(self):
            messagebox.showinfo(APP_TITLE, self.about_text())

        def run_selftest(self):
            passed, total, failures = selftest(verbose=False)
            if failures:
                messagebox.showerror(
                    "Self-test FAILED",
                    f"{passed}/{total} checks passed.\n\n" + "\n\n".join(failures[:6]),
                )
            else:
                messagebox.showinfo("Self-test", f"All {total} checks passed.")

        # -- batch replace ------------------------------------------------
        def toggle_batch(self, show: bool | None = None):
            """Show or hide the table to match the Batch Replace box. Hiding it
            keeps its contents."""
            if show is not None:
                self.batch_var.set(show)
            table = self.batch_table
            shown = str(table) in self.vpanes.panes()
            if self.batch_var.get() and not shown:
                self.vpanes.add(table, weight=1)
                self._show_find_options()
                self.update_idletasks()
                self._place_batch_sash()
                table.refresh()
            elif not self.batch_var.get() and shown:
                table.commit()
                table.close_preview()
                self._remember_batch_sash()
                self.vpanes.forget(table)
                self._show_find_options()
                self.input_pane.text.focus_set()

        def _place_batch_sash(self):
            height = self.vpanes.winfo_height()
            if str(self.batch_table) in self.vpanes.panes() and height > 1:
                self.vpanes.sashpos(0, round(height * (1 - self.batch_fraction)))

        def _remember_batch_sash(self):
            height = self.vpanes.winfo_height()
            if str(self.batch_table) in self.vpanes.panes() and height > 1:
                self.batch_fraction = 1 - self.vpanes.sashpos(0) / height

        def _on_any_click(self, event):
            if self.batch_var.get():
                self.batch_table.on_click(event)

        def _show_find_options(self):
            """The find options show while the find bar or the table is open."""
            if self.find_visible or self.batch_var.get():
                self.find_options.pack(side="left")
            else:
                self.find_options.pack_forget()

        # -- find & replace (input pane only) -----------------------------
        def toggle_find(self, show: bool | None = None):
            show = (not self.find_visible) if show is None else show
            if show:
                if not self.find_visible:
                    self.findbar.pack(fill="x", pady=(0, 4), after=self.toolbar)
                    self.find_visible = True
                    self._show_find_options()
                # Ctrl+F on an already-open bar focuses the field, as editors do.
                self.find_entry.focus_set()
                self.find_entry.selection_range(0, "end")
                self.update_match_count()
            elif not show and self.find_visible:
                self.findbar.pack_forget()
                self.find_visible = False
                self._show_find_options()
                self.input_pane.text.tag_remove("sel", "1.0", "end")
                self.input_pane.highlight_matches([])
                self.output_pane.highlight_matches([])
                self.input_pane.text.focus_set()

        def selected_pane_text(self) -> str | None:
            """The text selected in a pane, the focused pane first.

            None when nothing is selected, or when the selection spans more than
            one line: the Find field holds a single line."""
            try:
                focus = self.focus_get()
            except KeyError:        # focus on a Tk-internal widget, e.g. a popdown
                focus = None
            panes = sorted((self.input_pane, self.output_pane),
                           key=lambda pane: pane.text is not focus)
            for pane in panes:
                ranges = pane.text.tag_ranges("sel")
                if ranges:
                    chosen = pane.text.get(ranges[0], ranges[1])
                    return chosen if chosen and "\n" not in chosen else None
            return None

        def find_selection(self) -> None:
            """Ctrl+Shift+F: Ctrl+F, with the selected text put in the Find field."""
            chosen = self.selected_pane_text()
            if chosen is not None:
                self.find_var.set(chosen)
            self.toggle_find(True)

        def swap_find_replace(self) -> None:
            """The ↔ button: exchange the Find and Replace text."""
            find, replace = self.find_var.get(), self.repl_var.get()
            self.repl_var.set(find)
            self.find_var.set(replace)      # its trace updates the count and highlights

        HISTORY_LIMIT = 20

        def _remember(self, var, history: list[str], combo) -> None:
            """Push the current field value onto its history, most recent first."""
            value = var.get()
            if not value:
                return
            if value in history:
                history.remove(value)
            history.insert(0, value)
            del history[self.HISTORY_LIMIT:]
            combo.config(values=list(history))

        def _remember_find(self) -> None:
            self._remember(self.find_var, self.find_history, self.find_combo)

        def _remember_replace(self) -> None:
            self._remember(self.find_var, self.find_history, self.find_combo)
            self._remember(self.repl_var, self.repl_history, self.repl_combo)

        def _pattern(self) -> re.Pattern | None:
            needle = self.find_var.get()
            if not needle:
                return None
            flags = 0 if self.case_var.get() else re.IGNORECASE
            return re.compile(needle_pattern(needle, self.word_var.get()), flags)

        def _skip_ranges(self, text: str) -> list[tuple[int, int]]:
            """(start, end) of every comment line, unless Include comments is on."""
            if self.comments_var.get():
                return []
            return [(m.start(), m.end()) for m in COMMENT_LINE.finditer(text)]

        @staticmethod
        def _skipped(pos: int, skips: list[tuple[int, int]], starts: list[int]) -> bool:
            k = bisect.bisect_right(starts, pos) - 1
            return k >= 0 and pos < skips[k][1]

        def _matches(self, pat, text: str, pos: int = 0):
            """Matches of `pat` in `text` from `pos` on, skipping comment lines
            unless Include comments is ticked."""
            skips = self._skip_ranges(text)
            starts = [s for s, _ in skips]
            for m in pat.finditer(text, pos):
                if not self._skipped(m.start(), skips, starts):
                    yield m

        def update_match_count(self):
            if not self.find_visible:
                return
            pat = self._pattern()
            if pat is None:
                self.match_label.config(text="")
                self.refresh_find_highlight()
                return
            n = sum(1 for _ in self._matches(pat, self.input_pane.get()))
            self.match_label.config(text=f"{n} match{'' if n == 1 else 'es'}")
            self.refresh_find_highlight()

        def _match_ranges(self, pat, text: str):
            """(line, start_col, end_col) for every match, clamped to its own line."""
            line_starts = [0]
            for idx, ch in enumerate(text):
                if ch == "\n":
                    line_starts.append(idx + 1)
            ranges = []
            for m in self._matches(pat, text):
                line = bisect.bisect_right(line_starts, m.start()) - 1
                base = line_starts[line]
                line_end = (line_starts[line + 1] - 1 if line + 1 < len(line_starts)
                            else len(text))
                ranges.append((line + 1, m.start() - base, min(m.end(), line_end) - base))
            return ranges

        def refresh_find_highlight(self):
            """Grey every match of the current find term, in BOTH panes.

            The input pane also carries the blue selection marking the active match,
            which is the one Replace acts on. The output pane is read-only, so it
            gets grey only -- there is no active match to distinguish there.

            Because the two formats spell structure differently, a term matching in
            one pane need not match in the other: ';' appears only in Neutral,
            'EOR' only in ASCII. Tag and operand names appear in both.
            """
            pat = self._pattern() if self.hilite_var.get() and self.find_visible else None
            if pat is None:
                self.input_pane.highlight_matches([])
                self.output_pane.highlight_matches([])
                return
            self.input_pane.highlight_matches(
                self._match_ranges(pat, self.input_pane.get()))
            self.output_pane.highlight_matches(
                self._match_ranges(pat, self.output_pane.get()))

        def find_next(self):
            pat = self._pattern()
            if pat is None:
                return
            self._remember_find()
            text = self.input_pane.get()
            widget = self.input_pane.text
            start = widget.index("insert")
            offset = len(widget.get("1.0", start))
            m = next(self._matches(pat, text, offset), None)
            if m is None:
                m = next(self._matches(pat, text, 0), None)    # wrap around
            if m is None:
                self.status.config(text="No matches.")
                return
            s = f"1.0+{m.start()}c"
            e = f"1.0+{m.end()}c"
            self.refresh_find_highlight()
            widget.tag_remove("sel", "1.0", "end")
            widget.tag_add("sel", s, e)
            widget.mark_set("insert", e)
            widget.see(s)
            widget.focus_set()

        def replace_one(self):
            pat = self._pattern()
            if pat is None:
                return
            self._remember_replace()
            widget = self.input_pane.text
            try:
                sel_start, sel_end = widget.index("sel.first"), widget.index("sel.last")
            except tk.TclError:
                self.find_next()
                return
            selected = widget.get(sel_start, sel_end)
            text = self.input_pane.get()
            skips = self._skip_ranges(text)
            in_comment = self._skipped(len(widget.get("1.0", sel_start)), skips,
                                       [s for s, _ in skips])
            if pat.fullmatch(selected) and not in_comment:
                widget.delete(sel_start, sel_end)
                widget.insert(sel_start, self.repl_var.get())
                self.on_input_change()
            self.find_next()

        def replace_all(self):
            pat = self._pattern()
            if pat is None:
                return
            self._remember_replace()
            text = self.input_pane.get()
            repl = self.repl_var.get().replace("\\", "\\\\")
            # Replace only between the skipped comment lines (all of the text when
            # Include comments is on). A match never spans a line, so it never
            # straddles a comment boundary.
            pieces: list[str] = []
            count, last = 0, 0
            for start, end in self._skip_ranges(text) + [(len(text), len(text))]:
                segment, n = pat.subn(repl, text[last:start])
                pieces.append(segment)
                pieces.append(text[start:end])
                count += n
                last = end
            new = "".join(pieces)
            if count:
                self.set_input_text(new)
                self.do_convert()
            self.status.config(text=f"Replaced {count} occurrence{'' if count == 1 else 's'} "
                                    f"in the input pane.")
            self.update_match_count()

    root = tk.Tk()
    root.title(f"{APP_TITLE} {__version__}")
    root.geometry("1400x780")
    try:
        ttk.Style().theme_use("vista")
    except Exception:
        pass
    app = App(root)
    root.report_callback_exception = app.report_callback_error
    reports = collect_crash_reports()       # before this run's own log exists
    start_crash_log()
    if reports:
        root.after(300, lambda: app.show_crash_reports(reports))
    try:
        root.mainloop()
    finally:
        stop_crash_log()


# ---------------------------------------------------------------------------
def _ensure_console() -> None:
    """A --windowed PyInstaller build has no stdout, so --selftest would run
    silently. Re-attach to the console that launched us, if there is one."""
    if sys.stdout is not None:
        return
    try:
        import ctypes

        ATTACH_PARENT_PROCESS = -1
        if ctypes.windll.kernel32.AttachConsole(ATTACH_PARENT_PROCESS):
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            sys.stderr = sys.stdout
    except Exception:
        pass    # No console to attach to; the exit code still reports the result.


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        _ensure_console()
        _, _, failures = selftest(verbose=True)
        return 1 if failures else 0
    if "--crash-test" in argv:
        # Crash on purpose, as a real fault would, to check that the next
        # start shows a crash report. Nothing is converted or saved.
        import ctypes

        start_crash_log()
        ctypes.pythonapi.Py_FatalError(b"--crash-test: a deliberate crash to check "
                                       b"crash reports")
    if "--version" in argv:
        _ensure_console()
        print(f"{APP_TITLE} {__version__}")
        return 0
    if "--help" in argv or "-h" in argv:
        _ensure_console()
        print(__doc__)
        return 0
    launch_gui()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
