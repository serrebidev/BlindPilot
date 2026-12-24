"""Console output pasted into the prompt goes in as a code block."""

from __future__ import annotations

import pytest

import console_paste as cp

wx = pytest.importorskip("wx")

POWERSHELL = "PS C:\\dev> git status   \nOn branch main     \n"


@pytest.mark.parametrize(
    "text",
    [
        POWERSHELL,
        "C:\\dev>dir\n Volume in drive C",
        "me@host:~/dev$ ls\nfile",
        "me@host dev % ls\nfile",
        "Traceback (most recent call last):\n  File 'x'\n    ~~~~~^^^^\nValueError",
        "\n".join(word + " " * 40 for word in ("one", "two", "three")),
    ],
)
def test_console_output_is_recognised(text):
    assert cp.is_console(text)


@pytest.mark.parametrize(
    "text",
    [
        "PS C:\\dev> git status",  # one line
        "PS Note: this\nis prose",
        "C:\\dev is a folder\nand size>2GB",
        "me@example.com wrote\nthis",
        "```\nPS C:\\dev> git status\n```",
        "Two plain\nlines",
        "",
    ],
)
def test_prose_and_fenced_text_paste_as_they_are(text):
    assert not cp.is_console(text)


def test_the_block_is_trimmed_and_its_fence_cannot_be_closed_from_inside():
    assert cp.as_code_block("\r\nC:\\>a   \r\n  b\r\n\r\n") == "```console\nC:\\>a\n  b\n```"
    assert cp.as_code_block("x ```` y").startswith("`````console\n")


def test_an_open_code_block_is_seen():
    assert cp.ends_in_open_block("see\n```python\nx = 1\n")
    assert not cp.ends_in_open_block("```\nx\n```\nafter")
    assert cp.ends_in_open_block("````\n```\n")


def _box(frame, text=""):
    box = wx.TextCtrl(frame, style=wx.TE_MULTILINE | wx.TE_RICH2)
    box.SetValue(text)
    return box


def test_it_goes_on_lines_of_its_own_with_the_caret_below(frame):
    box = _box(frame, "Why this? \U0001f600")
    said: list[str] = []
    box.SetInsertionPointEnd()
    assert cp.insert(box, POWERSHELL, said.append)
    box.WriteText("Thanks")
    assert box.GetValue() == (
        "Why this? \U0001f600\n```console\nPS C:\\dev> git status\nOn branch main\n```\nThanks"
    )
    assert said == ["Pasted console output as a code block, 2 lines"]


def test_it_replaces_the_selection_and_lands_before_the_next_line(frame):
    box = _box(frame, "ab\nnext")
    box.SetSelection(1, 2)
    assert cp.insert(box, POWERSHELL, lambda _text: None)
    box.WriteText("X")
    assert box.GetValue() == "a\n```console\nPS C:\\dev> git status\nOn branch main\n```\nXnext"


def test_inside_a_code_block_being_typed_it_pastes_as_usual(frame):
    box = _box(frame, "```\n")
    box.SetInsertionPointEnd()
    assert not cp.insert(box, POWERSHELL, lambda _text: None)
    assert box.GetValue() == "```\n"
