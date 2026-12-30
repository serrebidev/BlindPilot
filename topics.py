"""Several separate questions in one tab, after The Chat Place 0.6.9 (AIChat #780).

A topic is a conversation of its own to the agent, so an earlier question
neither fills the context nor gets into the next answer. The tab keeps every
topic's rows. Only the current topic's session and turns are the tab's own, so
branching, rewinding and retrying cannot reach into another topic.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from localization import tr
from markdown_rows import Row
from task_list import TaskList

KIND = "topic"


@dataclass
class Topic:
    number: int
    name: str
    backend: str = ""
    session_id: str | None = None
    turns: list = field(default_factory=list)
    tasks: TaskList = field(default_factory=TaskList)
    decisions: list = field(default_factory=list)

    @property
    def title(self) -> str:
        return tr("Topic {number}: {name}", number=self.number, name=self.name)


def topics(panel) -> list[Topic]:
    """This tab's topics. They end with the rows that name them, so whatever
    replaces the conversation needs no code of its own here."""
    if not any(row.kind == KIND for row in getattr(panel, "_rows", [])):
        panel._topics = []
    return getattr(panel, "_topics", [])


def current(panel) -> Topic | None:
    found = topics(panel)
    return found[-1] if found else None


def at_row(panel, row: Row | None) -> Topic | None:
    """The topic a row belongs to: the last title at or above it."""
    number = 0
    for candidate in panel._rows:
        if candidate.kind == KIND:
            number = int(candidate.decision_id)
        if candidate is row:
            break
    return next((topic for topic in topics(panel) if topic.number == number), None)


def _title_row(topic: Topic, continued: bool = False) -> Row:
    label = topic.title
    if continued:
        label = tr("{topic}, continued", topic=label)
    return Row(
        kind=KIND, label=label, payload=label, response_number=0, decision_id=str(topic.number)
    )


def _store(panel, topic: Topic) -> None:
    topic.backend = panel._session_backend
    topic.session_id = panel._session_id
    topic.turns = panel._turns
    topic.tasks = panel.task_list
    topic.decisions = panel.decisions


def _load(panel, topic: Topic) -> None:
    # The held process and its subagents belong to the topic being left.
    panel._drop_held_backends()
    panel._forget_subagents()
    panel._session_id = topic.session_id
    panel._turns = topic.turns
    panel.task_list = topic.tasks
    panel.decisions = topic.decisions
    panel._pending_recovery = None
    panel._stream_response = None
    panel._streamed_assistant = ""
    panel.remote_bridge = ""
    panel.remote_url = ""


def why_not(panel) -> str:
    """Why this tab cannot change topic now, or nothing."""
    if panel._run_in_progress():
        return tr("Error: Wait for the running task to finish, then change topic")
    if getattr(panel, "_pending_messages", []):
        return tr("Error: Send or remove the queued messages first. They belong to this topic.")
    return ""


def start(panel, name: str) -> Topic:
    """Begin a topic; the next message is the first the agent hears of it."""
    found = topics(panel)
    if not found:
        first = Topic(1, " ".join(str(panel.tab_title or "").split()) or tr("First topic"))
        found = panel._topics = [first]
        panel._rows.insert(0, _title_row(first))
    _store(panel, found[-1])
    if not found[-1].turns:
        # Never written in, so there is nothing to keep.
        empty = found.pop()
        panel._rows = [
            row for row in panel._rows if row.kind != KIND or row.decision_id != str(empty.number)
        ]
    number = 1 + max((topic.number for topic in found), default=0)
    topic = Topic(number, name)
    found.append(topic)
    panel._rows.append(_title_row(topic))
    _load(panel, topic)
    panel._forget_codex_conversation_account()
    panel._refresh_list()
    return topic


def go_back_to(panel, topic: Topic) -> None:
    """Send to an earlier topic: it becomes the current one, at the end."""
    found = topics(panel)
    if topic is found[-1]:
        return
    _store(panel, found[-1])
    if not found[-1].turns:
        empty = found.pop()
        panel._rows = [
            row for row in panel._rows if row.kind != KIND or row.decision_id != str(empty.number)
        ]
    if topic is not found[-1]:
        found.remove(topic)
        found.append(topic)
        panel._rows.append(_title_row(topic, continued=True))
    _load(panel, topic)
    panel._refresh_list()


def rename(panel, topic: Topic, name: str) -> None:
    topic.name = name
    seen = False
    for row in panel._rows:
        if row.kind == KIND and row.decision_id == str(topic.number):
            row.label = row.payload = _title_row(topic, continued=seen).label
            seen = True
    panel._refresh_list()


def rows_of(panel, topic: Topic) -> list[Row]:
    """Every row of one topic, across the places it was continued."""
    rows, inside = [], False
    for row in panel._rows:
        if row.kind == KIND:
            inside = row.decision_id == str(topic.number)
        if inside:
            rows.append(row)
    return rows


def step(panel, direction: int) -> int | None:
    """The displayed index of the next or previous topic title."""
    here = panel._selected_row()
    marks = [index for index, row in enumerate(panel._displayed) if row.kind == KIND]
    if direction > 0:
        return next((index for index in marks if index > here), None)
    return next((index for index in reversed(marks) if index < here), None)
