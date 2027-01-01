"""Keystone parser: turn an assistant Markdown response into navigable rows.

Each assistant turn arrives as Markdown text. We run it through
``markdown-it-py`` to get a token stream, then flatten that into an ordered
list of :class:`Row` objects — one header row per response, one prose row per
paragraph / heading / list item / quote block, and one *code* row per fenced code
block.

Built for a screen-reader user, so prose is delivered as clean **plain text**:
emojis and decorative symbols are stripped, and Markdown syntax (``**bold**``,
``## headings``, ``` `code` ```, ``[link](url)``) is reduced to the words a
person actually wants to hear. Code rows keep pristine code so it can be copied
exactly.

This module is deliberately GUI-agnostic and has no wx dependency, so it can be
unit-tested in isolation (see ``tests/test_markdown_rows.py``).

Based on the original Claude Code Reader application by doubletaponair:
https://github.com/doubletaponair/claude-code-reader
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from markdown_it import MarkdownIt
from localization import tr

# A response is segmented with CommonMark rules plus tables. Tables are routine
# in agent output; without the rule a table reads as one prose row of pipes.
# No other extension is enabled, so the fence handling stays predictable.
_MD = MarkdownIt("commonmark").enable("table")

# Comments, and anything else between angle brackets in raw HTML. Only the words
# of a <details> or <div> block are wanted, never its tags.
_HTML_TAG_RE = re.compile(r"(?s)<!--.*?-->|</?([A-Za-z][\w-]*)[^>]*>")
# The tags that only shape text. Any other name is something the answer says,
# "clone <url>" or "a List<String>", and dropping it loses words.
_HTML_MARKUP = frozenset(
    "a abbr b big blockquote br center cite code dd del details div dl dt em font "
    "h1 h2 h3 h4 h5 h6 hr i img ins kbd li mark ol p picture pre q s samp small span "
    "strike strong sub summary sup table tbody td tfoot th thead tr tt u ul var".split()
)

# Container blocks we recurse INTO when they hold a fenced code block or a
# list, so that nested code still becomes its own pristine code row and each
# list item is reachable. Otherwise the whole container is a single prose row.
_CONTAINER_OPENS = {"blockquote_open", "list_item_open"}

_CODE_TYPES = {"fence", "code_block"}

# Codepoint ranges treated as "noise" for a screen reader: emoji, pictographs,
# dingbats, misc symbols, and the joiners / variation selectors that glue them
# together. Deliberately conservative — it avoids the Letterlike block (so ™ ®
# survive) and the Technical block (so ⌘ survives).
_NOISE_RANGES = (
    (0x200D, 0x200D),  # zero-width joiner
    (0x20D0, 0x20FF),  # combining marks incl. enclosing keycap
    (0x2600, 0x27BF),  # miscellaneous symbols + dingbats (⚠ ✅ ✨ ❌ ➡)
    (0x2B00, 0x2BFF),  # misc symbols & arrows (⭐ ⬆)
    (0xFE00, 0xFE0F),  # variation selectors (emoji presentation)
    (0x1F000, 0x1FAFF),  # emoji / pictograph blocks
)

# Friendly display names for common languages coding agents emit. Anything not
# listed falls back to a capitalised form of the info string.
_LANG_NAMES = {
    "py": "Python",
    "python": "Python",
    "js": "JavaScript",
    "javascript": "JavaScript",
    "ts": "TypeScript",
    "typescript": "TypeScript",
    "sh": "Shell",
    "bash": "Bash",
    "zsh": "Zsh",
    "json": "JSON",
    "yaml": "YAML",
    "yml": "YAML",
    "html": "HTML",
    "css": "CSS",
    "sql": "SQL",
    "c": "C",
    "cpp": "C++",
    "cs": "C#",
    "go": "Go",
    "rs": "Rust",
    "rust": "Rust",
    "java": "Java",
    "rb": "Ruby",
    "ruby": "Ruby",
    "php": "PHP",
    "swift": "Swift",
    "kt": "Kotlin",
    "md": "Markdown",
    "markdown": "Markdown",
    "xml": "XML",
    "toml": "TOML",
    "diff": "Diff",
    "text": "Plain text",
    "txt": "Plain text",
}


PREVIEW_LIMIT = 1024


def message_preview(text: str, hint: str = "") -> str:
    """Keep a single focus event from handing a whole document to speech."""
    if len(text) <= PREVIEW_LIMIT:
        return text
    return f"{text[:PREVIEW_LIMIT].rstrip()}… {hint or tr('Press Enter for full text.')}"


@dataclass
class Row:
    """One navigable row in the conversation list.

    ``label`` is what the screen reader announces on focus. ``payload`` is the
    exact text copied by the quick-copy action — pristine code for code rows,
    clean plain text for prose rows, the whole response for the header row.
    """

    # "header" | "prose" | "heading" | "list" | "quote" | "code", plus the
    # live-conversation kinds the GUI adds: "you" (the user's own message),
    # "thinking" (the backend's reasoning), "tool" (a tool it is running), "result"
    # (that tool's output), and "error" (why a turn failed).
    kind: str
    label: str
    payload: str
    response_number: int
    language: Optional[str] = None  # display name, code rows only
    lang_token: Optional[str] = None  # raw fence info word, code rows only
    source: Optional[str] = None  # original Markdown on headers, before speech cleanup
    message_start: bool = False
    list_start: bool = False
    item_start: bool = False
    decision_id: str = ""  # decision and option rows: the decision they belong to
    timestamp: float = field(default_factory=time.time, compare=False)


_NOISE = re.compile("[" + "".join(f"{chr(lo)}-{chr(hi)}" for lo, hi in _NOISE_RANGES) + "]")


def _strip_noise(text: str) -> str:
    """Remove emoji / decorative symbols. Does not touch whitespace, so it is
    safe to run over the whole response including code."""
    return _NOISE.sub("", text) if text else text


# Public name for the same thing: `session_history` titles past conversations
# with their first message, which has to be cleaned the way row labels are.
strip_noise = _strip_noise


def _flatten(text: str) -> str:
    """Collapse whitespace/newlines so a block reads as one logical line.

    Row labels carry the *full* text (no truncation) — the screen reader reads
    the label, so cutting it off would cut off the spoken paragraph mid-word.
    """
    return " ".join(text.split())


def _tidy_prose(text: str) -> str:
    """Collapse the double spaces left where an emoji was removed, preserving
    line breaks and leading indentation."""
    lines = []
    for line in text.split("\n"):
        lead_len = len(line) - len(line.lstrip(" "))
        lead, rest = line[:lead_len], line[lead_len:]
        lines.append(lead + re.sub(r"[ \t]{2,}", " ", rest).rstrip())
    return "\n".join(lines).strip()


def _html_words(markup: str) -> str:
    """Raw HTML without its tags and comments; placeholders stay as written."""

    def words(match: re.Match) -> str:
        name = match.group(1) or ""
        # A lone capital is a type, as in List<A>, not the tag.
        if name and (name.lower() not in _HTML_MARKUP or (len(name) == 1 and name.isupper())):
            return match.group(0)
        return "\n" if name.lower() == "br" else ""

    return _HTML_TAG_RE.sub(words, markup)


def _inline_plain_text(inline_tok) -> str:
    """Plain text of an inline token: words only, no Markdown markup.

    Markdown-it represents emphasis/links/etc. as a *flat* list of
    ``*_open`` / ``*_close`` children with the visible text as ``text`` tokens
    in between, so concatenating the text (and inline code) children yields the
    readable string with the syntax markers dropped.
    """
    parts: List[str] = []
    for child in inline_tok.children or []:
        if child.type in ("text", "code_inline"):
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        elif child.type == "html_inline":
            parts.append(_html_words(child.content).replace("\n", " "))
        elif child.type == "image":
            if child.content:
                parts.append(child.content)  # alt text
    return "".join(parts)


def _html_block_text(tok) -> str:
    # Entities are decoded last, so an escaped "&lt;b&gt;" is not taken for a tag.
    return _tidy_prose(html.unescape(_html_words(tok.content)))


def _block_plain_text(inner: list) -> str:
    """Readable plain text for a block, joining its inline runs by line."""
    runs = [
        _html_block_text(t) if t.type == "html_block" else _inline_plain_text(t)
        for t in inner
        if t.type in ("inline", "html_block")
    ]
    return "\n".join(run for run in runs if run)


def _lang_display(info: str) -> str:
    """First token of a fence info string mapped to a friendly name."""
    token = (info or "").strip().split()[0] if (info or "").strip() else ""
    if not token:
        return ""
    return _LANG_NAMES.get(token.lower(), token[:1].upper() + token[1:])


def _line_count(code: str) -> int:
    if not code:
        return 0
    return code.count("\n") + 1


def _match_close(tokens: list, open_idx: int) -> int:
    """Index of the ``*_close`` token matching the open token at ``open_idx``.

    Uses the token ``nesting`` field (+1 open, -1 close, 0 self-closing) so it
    works regardless of how blocks of the same type are nested.
    """
    depth = 0
    for k in range(open_idx, len(tokens)):
        depth += tokens[k].nesting
        if depth == 0:
            return k
    return len(tokens) - 1


def _contains_code(tokens: list) -> bool:
    return any(t.type in _CODE_TYPES for t in tokens)


def _sentence_ended(text: str) -> str:
    """`text` with a full stop when it does not already end a sentence."""
    flat = _flatten(text)
    if not flat or flat[-1] in ".!?…":
        return flat
    return f"{flat}."


def _list_sentences(text: str) -> str:
    """List items as sentences, so they do not run together when read aloud."""
    items = [_sentence_ended(line) for line in text.splitlines() if line.strip()]
    return " ".join(item for item in items if item)


def _prose_label(kind: str, text: str) -> str:
    flat = _flatten(text)
    # Headings read as plain text (no "Heading:" prefix). Lists and quotes keep
    # a short cue so their structure is still obvious when navigating by ear.
    if kind == "list":
        return tr("List: {text}", text=flat)
    if kind == "quote":
        return tr("Quote: {text}", text=flat)
    return flat


def _kind_for(open_type: str) -> str:
    if open_type == "heading_open":
        return "heading"
    if open_type == "list_item_open":
        return "list"
    if open_type == "blockquote_open":
        return "quote"
    return "prose"


def _lang_token(info: str) -> str:
    """First word of a fence info string, exactly as written."""
    stripped = (info or "").strip()
    return stripped.split()[0] if stripped else ""


def _code_row(tok, response_number: int) -> Row:
    code = tok.content.rstrip("\n")
    lang = _lang_display(tok.info)
    n = _line_count(code)
    size = tr("1 line") if n == 1 else tr("{count} lines", count=n)
    if lang:
        label = tr("Code block, {language}, {size}", language=tr(lang), size=size)
    else:
        label = tr("Code block, {size}", size=size)
    return Row(
        kind="code",
        label=label,
        payload=code,
        response_number=response_number,
        language=lang or None,
        lang_token=_lang_token(tok.info) or None,
    )


def _prose_row(text: str, response_number: int, label: Optional[str] = None) -> Row:
    return Row(
        kind="prose",
        label=_flatten(text) if label is None else label,
        payload=text,
        response_number=response_number,
    )


def _emit_table(inner: list, rows: List[Row], response_number: int) -> None:
    """One prose row per table row, cells read out in plain words.

    The header row comes first, as written. A screen reader has no way to
    show a grid, so "Row: a, b, c" is what a listener can follow.
    """
    for k, tok in enumerate(inner):
        if tok.type != "tr_open":
            continue
        row_tokens = inner[k + 1 : _match_close(inner, k)]
        cells = [_flatten(_inline_plain_text(t)) for t in row_tokens if t.type == "inline"]
        text = ", ".join(cell for cell in cells if cell)
        if text:
            rows.append(_prose_row(text, response_number, label=tr("Row: {text}", text=text)))


def _emit(tokens: list, rows: List[Row], response_number: int) -> None:
    """Walk a token sequence, appending prose and code rows in document order."""
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok.type in _CODE_TYPES:
            rows.append(_code_row(tok, response_number))
            i += 1
            continue
        if tok.type == "html_block":
            # Self-closing, so the nesting walk below never saw it and the
            # words inside a <details> or <div> block were lost.
            text = _html_block_text(tok)
            if text:
                rows.append(_prose_row(text, response_number))
            i += 1
            continue
        if tok.nesting == 1:
            close_idx = _match_close(tokens, i)
            inner = tokens[i + 1 : close_idx]
            if tok.type == "table_open":
                _emit_table(inner, rows, response_number)
                i = close_idx + 1
                continue
            # Preserve list boundaries even for adjacent lists, nested lists
            # and items whose first block is code.
            start = len(rows)
            if tok.type in ("bullet_list_open", "ordered_list_open"):
                _emit(inner, rows, response_number)
                if len(rows) > start:
                    rows[start].list_start = True
                i = close_idx + 1
                continue
            # Recurse into a container only to rescue a nested code fence or
            # list item; otherwise the whole container is one prose row.
            if tok.type in _CONTAINER_OPENS and (
                _contains_code(inner) or any(t.type == "list_item_open" for t in inner)
            ):
                _emit(inner, rows, response_number)
            else:
                payload = _tidy_prose(_block_plain_text(inner))
                if payload and _kind_for(tok.type) == "list":
                    payload = _list_sentences(payload)
                if payload:
                    kind = _kind_for(tok.type)
                    rows.append(
                        Row(
                            kind=kind,
                            label=_prose_label(kind, payload),
                            payload=payload,
                            response_number=response_number,
                        )
                    )
            if tok.type == "list_item_open" and len(rows) > start:
                rows[start].item_start = True
            i = close_idx + 1
            continue
        i += 1


def response_header_label(response_number: int, first: str = "") -> str:
    """What a response's header row announces: its number and, once any of
    the response's text exists, the words it begins with. A header that
    announced only its number left a reader arrowing to it with nothing but
    "Response 12" for the newest message in the list."""
    first = " ".join((first or "").split())
    if not first:
        return tr("Response {n}", n=response_number)
    return tr("Response {n}: {first}", n=response_number, first=first)


def parse_response(text: str, response_number: int) -> List[Row]:
    """Segment one assistant response into an ordered list of rows.

    The first row is always the header (``"Response N"`` plus the words the
    response begins with), whose payload is the full response text
    (emoji-stripped) so quick-copy on the header yields the whole response.
    """
    full = _strip_noise((text or "").strip())
    header = Row(
        kind="header",
        label=response_header_label(response_number),
        payload=full,
        response_number=response_number,
        source=text or "",
    )
    rows: List[Row] = [header]
    if not full:
        return rows
    tokens = _MD.parse(full)
    _emit(tokens, rows, response_number)
    if len(rows) > 1:
        rows[1].message_start = True
        header.label = response_header_label(response_number, rows[1].label)
    return rows


# Cues written in front of a row's text when it is copied as part of a
# transcript, so the copied text still says who or what produced each part.
# Prose, headings, lists and quotes are the assistant's answer and get none.
_TRANSCRIPT_CUES = {
    "you": "You:",
    "thinking": "Thinking:",
    "result": "Result:",
}


def _transcript_block(row: Row) -> str:
    """One row rendered for the clipboard, cue included, code in a fence."""
    if row.kind == "code":
        # Longer than any run of the fence character inside, or a ``` line in
        # the code would close the fence early. Tildes when the language token
        # holds a backtick, which CommonMark forbids after a backtick fence.
        mark = "~" if "`" in (row.lang_token or "") else "`"
        runs = re.findall(re.escape(mark) + "+", row.payload)
        fence = mark * max(3, max((len(run) for run in runs), default=0) + 1)
        return f"{fence}{row.lang_token or ''}\n{row.payload}\n{fence}"
    cue = _TRANSCRIPT_CUES.get(row.kind)
    if cue:
        return f"{tr(cue)} {row.payload}" if row.payload else tr(cue)
    return row.payload


def answer_text(rows: List[Row], response_number: int) -> str:
    """The answer alone, for C: not the person's message, thinking or tool steps.

    A response without an answer, such as one that failed or a command's
    output, gives whatever else came back. "" when nothing has.
    """
    mine = [row for row in rows if row.response_number == response_number and row.kind != "you"]
    steps = ("thinking", "tool", "result", "notice", "decision", "option", "error")
    answer = [row for row in mine if row.kind not in steps]
    return reassemble(answer, response_number) or reassemble(mine, response_number)


def reassemble(rows: List[Row], response_number: int) -> str:
    """Everything the list holds for one response, for 'copy whole response'.

    Walks that response's rows in list order — your own message, thinking, tool
    steps, tool results and the answer itself — so the clipboard gets the whole
    block from start to finish, exactly as it reads on screen. Code rows come
    back fenced; the rest are prefixed with the same cue the row announces.

    The header row is skipped: its payload is the answer text that the prose and
    code rows already carry. If a response somehow has nothing but a header (no
    segments arrived), its payload is used so the copy is never empty.
    """
    blocks: List[str] = []
    header_payload = ""
    for row in rows:
        if row.response_number != response_number:
            continue
        if row.kind == "header":
            header_payload = header_payload or row.payload
            continue
        block = _transcript_block(row)
        if block:
            blocks.append(block)
    if not blocks:
        return header_payload
    return "\n\n".join(blocks)


# For a page somebody reads: raw HTML in an answer is shown as text, never run.
_MD_PAGE = MarkdownIt("commonmark", {"html": False}).enable("table")


def markdown_page(text: str, title: str, viewer: bool = False) -> str:
    """A whole HTML page of `text` rendered as Markdown, for browse mode.

    `viewer`: the page is for BlindPilot's own web view. On macOS, wx's Copy()
    -- what Command+C runs there -- is a script wx evaluates, and
    `default-src 'none'` refused it, so nothing was copied. The viewer's page
    allows `eval` only: inline scripts, handlers and `javascript:` links in an
    answer are still refused. Exported pages keep the stricter policy.
    """
    scripts = " script-src 'unsafe-eval';" if viewer else ""
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        # Nothing an answer names is fetched: an image or stylesheet URL in it
        # would otherwise be loaded the moment the page opens.
        '<meta http-equiv="Content-Security-Policy" '
        f"content=\"default-src 'none';{scripts} style-src 'unsafe-inline'\">"
        f"<title>{html.escape(title)}</title></head>\n<body>\n"
        f"<h1>{html.escape(title)}</h1>\n{_MD_PAGE.render(text)}</body></html>\n"
    )


def reassemble_all(rows: List[Row], header: str = "") -> str:
    """Every row in the list, start to finish, for 'copy whole conversation'.

    Same rendering as :func:`reassemble`, in one run over the whole list, with
    each response header kept as a ``Response N`` line so the responses stay
    told apart. An export passes ``"## Response {}"`` to make those headings.
    """
    blocks: List[str] = []
    for row in rows:
        if row.kind == "header":
            blocks.append(
                header.format(row.response_number)
                if header
                else response_header_label(row.response_number)
            )
            continue
        block = _transcript_block(row)
        if block:
            blocks.append(block)
    return "\n\n".join(blocks)


# Sentence-ending punctuation, or the end of a paragraph, either of which is a
# place a listener expects the reading to stop. Lives here rather than beside
# its first caller so both the streaming backends and the Hermes worker can
# share one definition without importing each other.
_SENTENCE_END_RE = re.compile(r"(?s)^.*(?:[.!?:;…][\"'”’)\]]*(?=\s|$)|\n)")
# The same, but a stop at the very end of a still-growing stream does not
# count: the next delta may carry on the word, as "*." then "txt" did.
_LIVE_SENTENCE_END_RE = re.compile(r"(?s)^.*(?:[.!?:;…][\"'”’)\]]*(?=\s)|\n)")
# Characters that can end a sentence, for the streamer's cheap first look.
_SENTENCE_MARKS = ".!?:;…\n\"'”’)]"


def complete_sentences(text: str) -> str:
    """The part of ``text`` that reads as finished, or nothing yet."""
    match = _SENTENCE_END_RE.search(text)
    return match.group(0).rstrip() if match else ""


def release_finished(text: str, streamed: int, emit: Callable[[str], None]) -> int:
    """Speak the sentences ``text`` has finished past ``streamed``.

    The listener hears the answer while the model is still writing it, rather
    than waiting for the whole turn. Only finished sentences go out: the live
    edge of the stream is a half-written word, and half a word read aloud is
    what makes a run sound broken.

    Returns how much of ``text`` has now been spoken, for the caller to keep.
    Lives here beside ``complete_sentences`` because every backend that
    streams an answer needs exactly this, and each having its own copy is how
    two of them end up releasing on different rules.
    """
    if len(text) <= streamed:
        return streamed
    match = _LIVE_SENTENCE_END_RE.search(text[streamed:])
    spoken = match.group(0).rstrip() if match else ""
    if not spoken:
        return streamed
    emit(spoken)
    return streamed + len(spoken)


class SentenceStreamer:
    """Release a delta stream as finished sentences, incrementally.

    ``release_finished`` takes the whole answer so far, so a caller that
    calls it per token delta re-joins and re-scans the answer on every
    delta: work grows with the square of the answer's length, and a long
    answer gets slower the longer it runs — where a terminal just appends.
    This keeps only the unreleased tail. ``feed`` is handed each new delta
    and emits at most the sentences that delta finished; ``flush`` releases
    what is left when nothing more is coming. The release rule is exactly
    ``release_finished``'s: a sentence is finished only once the text after
    its punctuation has arrived, so a torn word is never spoken.
    """

    def __init__(self, emit: Callable[[str], None], live_edge: bool = True) -> None:
        self._emit = emit
        self._pending = ""
        self._said: list[str] = []
        # Hermes releases with `complete_sentences`, where a stop at the
        # buffer's end counts; the other backends hold that stop back
        # because the next delta may carry the word on.
        self._end_re = _LIVE_SENTENCE_END_RE if live_edge else _SENTENCE_END_RE

    def feed(self, delta: str) -> None:
        if not delta:
            return
        # A delta with no sentence end of its own cannot finish one —
        # unless it opens with the whitespace a trailing stop was waiting
        # for. Scanning the whole unreleased tail on every other delta is
        # what made a long unpunctuated paragraph cost its square again.
        opens_a_gap = delta[0].isspace() and self._pending.endswith(tuple(_SENTENCE_MARKS))
        self._pending += delta
        if not opens_a_gap and not any(mark in delta for mark in _SENTENCE_MARKS):
            return
        match = self._end_re.search(self._pending)
        spoken = match.group(0).rstrip() if match else ""
        if not spoken:
            return
        self._pending = self._pending[len(spoken) :]
        self._said.append(spoken)
        self._emit(spoken)

    def finish(self, text: str) -> None:
        """Release what is left of ``text``, the message as it finally stood.

        The stream can break off partway and the whole message still arrive,
        so what is left is measured against the message, not the deltas. One
        that no longer starts with what was said is released whole.
        """
        text, said = text.lstrip(), "".join(self._said).lstrip()
        self._pending = text[len(said) :] if text.startswith(said) else text
        self.flush()

    def flush(self) -> None:
        # A trailing newline is nothing to say, as in `release_remainder`.
        if self._pending.strip():
            self._emit(self._pending)
        self._pending = ""


def release_remainder(text: str, streamed: int, emit: Callable[[str], None]) -> int:
    """Speak whatever of ``text`` is left, finished or not.

    What the end of a turn calls: nothing more is coming, so the half-written
    edge ``release_finished`` held back is all there will ever be of it.
    """
    # A trailing newline is nothing to say; emitting it reads as a blank row.
    if text[streamed:].strip():
        emit(text[streamed:])
    return len(text)


# Where a sentence ends: a stop, any closing marks, then a space. Not before a
# small letter, which is what follows "e.g." and not what starts a sentence.
_SPEECH_STOP_RE = re.compile(r"[.!?…][\"'”’)\]*_`~]*(?=\s)(?!\s+[a-zß-öø-ÿ])|[。！？][”’」』）]*")
_SPEECH_FENCE_RE = re.compile(r"\s*(?:(?:[-*+>]|\d{1,9}[.)])\s+)*(`{3,}|~{3,})(.*)")
# A heading or list item: whatever was before it has ended.
_SPEECH_ITEM_RE = re.compile(r"\s*(?:[-*+]|#{1,6}|\d{1,9}[.)])\s")
_OPEN_MARK_RES = (
    re.compile(r"`+"),
    re.compile(r"~~"),
    re.compile(r"(?<=[^\s*])\*+|\*+(?=[^\s*])"),
    re.compile(r"(?<!\w)_|_(?!\w)"),
)


def _marks_closed(text: str) -> bool:
    """Whether emphasis, code spans and links opened in `text` also end in it."""
    return (
        all(len(mark.findall(text)) % 2 == 0 for mark in _OPEN_MARK_RES)
        and text.count("[") <= text.count("]")
        and not re.search(r"\]\([^)]*$", text)
    )


def split_for_speech(text: str) -> tuple[str, str]:
    """Markdown still arriving, as (what can be spoken now, what has to wait).

    The first part ends at a sentence, a list item, a heading or a paragraph,
    never inside a code block, a table or a pair of emphasis marks, so
    ``spoken_text`` reads each part as it would have read the whole.
    """
    ready = position = 0
    fence = ""
    in_table = False
    for line in text.splitlines(keepends=True):
        start, position = position, position + len(line)
        mark = _SPEECH_FENCE_RE.match(line)
        if fence:
            if mark and line.endswith("\n") and mark[1].startswith(fence) and not mark[2].strip():
                fence, ready = "", position
            continue
        if mark and not (mark[1][0] == "`" and "`" in mark[2]):
            fence, ready, in_table = mark[1], start, False
            continue
        if line.lstrip().startswith("|"):
            if not in_table:
                in_table, ready = True, start
            continue
        if in_table or _SPEECH_ITEM_RE.match(line):
            in_table, ready = False, start
        if not line.strip():
            if line.endswith("\n"):
                ready = position
            continue
        for stop in _SPEECH_STOP_RE.finditer(text, start, position + 80):
            if stop.start() >= position:
                break
            part = text[ready : stop.end()]
            # "1." opens a list item; it does not end a sentence.
            if _marks_closed(_SPEECH_ITEM_RE.sub("", part, count=1)) and not re.fullmatch(
                r"\s*\d+\.", part
            ):
                ready = stop.end()
    return text[:ready], text[ready:]


def spoken_text(text: str, *, code_blocks: bool = True) -> str:
    """A whole reply as it should be read aloud, in sentences.

    No markdown marks: emphasis, headings and links come out as their words.
    A code block is named, never read out ("Code block, Python, 3 lines."),
    or left out altogether when `code_blocks` is false. List items are
    sentences, and a heading is closed with a full stop so it does not run
    into the text after it. For announcements and last-message summaries;
    the navigable rows keep their own labels.
    """
    parts: List[str] = []
    for row in parse_response(text, 1)[1:]:
        if row.kind == "code":
            if code_blocks:
                parts.append(f"{row.label}.")
        elif row.payload.strip():
            parts.append(_sentence_ended(row.payload))
    return " ".join(parts)
