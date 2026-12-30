"""The stand-ins this suite shares, instead of a copy per file.

Every one of these was written out by hand in several test files at once, so
a change to the thing being stood in for meant finding all the copies. They
are deliberately small and deliberately not `unittest.mock`: a test asserts on
what a stub recorded, and a plain list of names reads better in a failure than
a call-args repr does.
"""

from __future__ import annotations


class Earcons:
    """The sound player, recording each cue by name in the order it played.

    One list rather than a counter per cue: the order the cues came in is
    itself something tests assert on, and a count is `calls.count(...)` away.
    """

    def play(self, _cue):
        return False

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.enabled = True
        self.cues: dict = {}

    def play_send(self, backend: str = "") -> None:
        self.calls.append("send")

    def play_received(self) -> None:
        self.calls.append("received")

    def play_error(self) -> None:
        self.calls.append("error")

    def start_progress(self) -> None:
        self.calls.append("start")

    def stop_progress(self) -> None:
        self.calls.append("stop")

    def set_enabled(self, enabled) -> None:
        self.enabled = enabled

    def set_cues(self, cues) -> None:
        self.cues = cues


class Button:
    """A `wx.Button` stand-in that remembers whether it is enabled.

    `__bool__` is always True because the panel checks `if self.send_btn:`
    before touching it, and a stub that answered by its own emptiness would
    make those guards skip the very call under test.
    """

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled

    def Enable(self, value: bool = True) -> None:
        self.enabled = bool(value)

    def Disable(self) -> None:
        self.enabled = False

    def __bool__(self) -> bool:
        return True


class Prompt:
    """A `wx.TextCtrl` stand-in over a single string."""

    def __init__(self, text: str = "") -> None:
        self._text = text

    def GetValue(self) -> str:
        return self._text

    def SetValue(self, text: str) -> None:
        self._text = text

    def SetInsertionPointEnd(self) -> None:
        """Where the caret goes after text is put in is not a stub's business."""


class KeyEvent:
    """A key event a dialog's `_on_key` can read and skip."""

    def __init__(
        self,
        key: int,
        shift: bool = False,
        control: bool = False,
        alt: bool = False,
        cmd: bool = False,
    ) -> None:
        self._key = key
        self._shift = shift
        self._control = control
        self._alt = alt
        self._cmd = cmd
        self.skipped = False

    def GetKeyCode(self) -> int:
        return self._key

    def ShiftDown(self) -> bool:
        return self._shift

    def ControlDown(self) -> bool:
        return self._control

    def AltDown(self) -> bool:
        return self._alt

    def CmdDown(self) -> bool:
        return self._cmd

    def Skip(self) -> None:
        self.skipped = True


def panel_stub(base=None, **overrides):
    """A `SessionPanel` stand-in carrying the state its handlers touch.

    A plain function rather than a fixture: a test builds one where it needs
    one, often two in the same test, and says in the call what makes this
    panel different. Anything named in `overrides` is set last and wins, so a
    file that needs a different worker, backend or recorder passes it here
    instead of restating the twenty attributes it agrees with.

    Defaults match what the real panel would be read as: where the panel
    itself reads an attribute through `getattr(self, name, default)`, the
    value here is that same default, so carrying the attribute cannot change
    what a handler does.

    `base` is for the handlers that ask `isinstance(page, SessionPanel)`: a
    test that stands in for the class itself passes its own, and the state
    below is put on an instance of that instead of a throwaway type.
    """
    import blindpilot_app as app

    panel = (base or type("PanelStub", (), {}))()

    # ----- the turn -----
    panel._worker = None
    panel._turns = []
    panel._rows = []
    panel._response_count = 0
    panel._stream_response = None
    panel._streamed_assistant = ""
    panel._stopping = False
    panel._assistant_narrated_this_turn = True
    panel._session_backend = app.BACKEND_CLAUDE
    panel._session_title = ""
    panel._claude_generation = 0
    panel._museai_main_serial = 0
    panel._held_hermes = None
    panel._museai_worker_extra = lambda files: app.SessionPanel._museai_worker_extra(panel, files)
    # The real method, so a stub starts each conversation on the Account the
    # saved choice names rather than on whatever the previous one used.
    panel._forget_codex_conversation_account = lambda: (
        app.SessionPanel._forget_codex_conversation_account(panel)
    )

    # ----- what it would show and say -----
    panel._earcons = Earcons()
    panel._show_working = lambda: None
    panel._hide_working = lambda: None
    panel.send_btn = Button()
    panel.steer_btn = Button()
    panel.stop_btn = Button()
    panel.announced: list[str] = []
    panel.status: list[str] = []
    # The real `_announce` speaks and mirrors to the status bar; a stub that
    # only recorded one of the two would hide which of them a caller used.
    panel._announce = lambda text, urgent=False: (
        panel.announced.append(text),
        panel.status.append(text),
    )
    panel._set_status = lambda text: panel.status.append(text)
    panel._speak_response_if_enabled = lambda _text: None
    panel._say = lambda _text, _kind="assistant": False

    # ----- what a tab closing has to put down -----
    panel._dictation_timer = None
    panel._close_question_dialog = lambda: None

    # ----- the list of rows -----
    panel._displayed = []
    panel._search_term = ""
    panel._row_starts = []
    panel._refresh_list = lambda: None
    # ----- focus: a stub panel has no window, so nothing is focused -----
    # _on_send anchors focus on the prompt after starting a turn, and
    # _on_worker_finished returns it there at turn end; both are no-ops
    # here, where there is no window for focus to land on (issue #25).
    panel.focus_prompt = lambda: None
    panel._focus_is_on_bottom_row = lambda: False
    panel._focus_is_in_conversation = lambda: False
    panel._row_count = lambda: len(panel._displayed)
    panel._selected_row = lambda: app.SessionPanel._selected_row(panel)
    panel._select_row = lambda index: app.SessionPanel._select_row(panel, index)
    panel._append_rows = lambda rows: app.SessionPanel._append_rows(panel, rows)

    # ----- the real methods, where a stub could quietly disagree with the
    # window about whether a turn is running or how one ends -----
    panel._run_in_progress = lambda: app.SessionPanel._run_in_progress(panel)
    panel._finish_stopped_turn = lambda: app.SessionPanel._finish_stopped_turn(panel)
    panel._worker_complete = lambda text: app.SessionPanel._worker_complete(panel, text)
    # ----- the subagents list: the real bookkeeping, no native list -----
    panel._subagents = {}
    panel._subagent_ids = []
    panel._subagent_view = None
    panel._subagents_outlive_turn = False
    panel._refresh_subagents = lambda: None
    panel._on_subagent = lambda *report: app.SessionPanel._on_subagent(panel, *report)
    panel._settle_subagents = lambda: app.SessionPanel._settle_subagents(panel)
    panel._prune_subagents = lambda: app.SessionPanel._prune_subagents(panel)
    panel._forget_subagents = lambda: app.SessionPanel._forget_subagents(panel)
    # Streamed answer text becomes rows a finished Markdown block at a time.
    panel._live_answer = None
    panel._stream_answer_rows = lambda text, n, speaker: app.SessionPanel._stream_answer_rows(
        panel, text, n, speaker
    )
    panel._add_live_answer_rows = lambda final: app.SessionPanel._add_live_answer_rows(panel, final)
    panel._flush_live_answer = lambda: app.SessionPanel._flush_live_answer(panel)

    for name, value in overrides.items():
        setattr(panel, name, value)
    return panel
