"""Console output pasted into a message goes in as a code block.

Adapted from The Chat Place 0.6.8 (AIChat #926, MIT licence). Text copied from
a console window arrives unmarked and padded with spaces to the window's width,
so it reads as one long paragraph. Only clear console output counts: a shell
prompt, a PowerShell or Python error, or several padded lines. Text that already
holds a fence, or is a single line, pastes as it is.
"""

from __future__ import annotations

import re
import sys
from typing import Callable

import wx
from localization import tr

# Each prompt starts with the place it is in, never with words, so prose that
# happens to start with "PS", a path or an email address is not taken for one.
_PROMPT = re.compile(
    r"^(?:PS (?:[A-Za-z]:\\|[A-Za-z]{2,}:\\|/|~|\\\\)(?:[^\s<>|\"][^\n<>|\"]{0,259})?>"
    r"|[A-Za-z]:\\[^\n<>|\"*?]{0,260}(?<![ =-])>(?!\d)"
    r"|[\w.-]+@[\w.-]+:[^\s$#]*[$#](?: |$)"
    r"|[\w.-]+@[\w.-]+ [^\s%]+ %(?: |$))"
)
_ERROR = re.compile(
    r"^(?:\s*\+ ~{3,}\s*$"
    r"|\s*\+ (?:CategoryInfo|FullyQualifiedErrorId)\s*:"
    r"|At line:\d+ char:\d+"
    r"|Traceback \(most recent call last\):)"
)
# Indented at most three spaces. Python underlines failing code with ~ and ^,
# further in, and that is never a fence.
_FENCE = re.compile(r"^ {0,3}(?:> ?)*(`{3,}|~{3,}(?![^\n]*\^))")
_PADDING = re.compile(r"\S {20,}$")


def _lines(text: str) -> list[str]:
    # A rich edit control keeps Shift+Enter as a vertical tab.
    return re.split(r"\r\n|[\r\n\x0b]", text)


def is_console(text: str) -> bool:
    """Whether pasted text is console output to put in a code block."""
    lines = _lines(text)
    filled = [line for line in lines if line.strip()]
    if len(filled) < 2 or any(_FENCE.match(line) for line in lines):
        return False
    if any(_PROMPT.match(line) or _ERROR.match(line) for line in filled):
        return True
    padded = sum(1 for line in filled if _PADDING.search(line))
    return padded >= 3 and padded * 2 >= len(filled)


def as_code_block(text: str) -> str:
    """The text without its padding, in a fence nothing inside it can close."""
    body = "\n".join(line.rstrip() for line in _lines(text)).strip("\n")
    longest = max((len(run) for run in re.findall(r"`+", body)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}console\n{body}\n{fence}"


def ends_in_open_block(text: str) -> bool:
    """Whether text ends inside a code block it opened and did not close."""
    fence = ""
    for line in _lines(text):
        match = _FENCE.match(line)
        if not match:
            continue
        mark = match.group(1)
        if not fence:
            fence = mark
        elif mark[0] == fence[0] and len(mark) >= len(fence) and not line[match.end() :].strip():
            fence = ""
    return bool(fence)


def paste(box: wx.TextCtrl, announce: Callable[[str], None]) -> bool:
    """Paste the clipboard's console output as a code block. False: paste as usual."""
    data = wx.TextDataObject()
    if not wx.TheClipboard.Open():
        return False
    try:
        # Files and pictures were looked for first; GetData is False without text.
        if not wx.TheClipboard.IsSupported(wx.DataFormat(wx.DF_UNICODETEXT)):
            return False
        if not wx.TheClipboard.GetData(data):
            return False
    finally:
        wx.TheClipboard.Close()
    return insert(box, data.GetText(), announce)


def insert(box: wx.TextCtrl, text: str, announce: Callable[[str], None]) -> bool:
    """Put console output over the box's selection, on lines of its own."""
    if not is_console(text):
        return False
    start, end = box.GetSelection()
    if sys.platform == "darwin":
        # GetRange gives nothing there once the text holds an emoji: positions
        # count it as two, and the range is then past the end of the string.
        units = box.GetValue().encode("utf-16-le")
        before = units[: start * 2].decode("utf-16-le", "ignore")
        after = units[end * 2 :].decode("utf-16-le", "ignore")
    else:
        before = box.GetRange(0, start)
        after = box.GetRange(end, box.GetLastPosition())
    if ends_in_open_block(before):
        return False  # its fence would close the block being typed
    block = as_code_block(text)
    lead = "" if not before or before[-1] in "\r\n\x0b" else "\n"
    follows = after[:1] in ("\r", "\n", "\x0b") and bool(after)
    # One edit, as a paste is, so one Ctrl+Z undoes it.
    box.Replace(start, end, lead + block + ("" if follows else "\n"))
    if follows:
        box.SetInsertionPoint(box.GetInsertionPoint() + 1)
    count = block.count("\n") - 1
    announce(
        tr("Pasted console output as a code block, 1 line")
        if count == 1
        else tr("Pasted console output as a code block, {count} lines", count=count)
    )
    return True
