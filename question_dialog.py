"""The question dialog a backend's mid-run question is asked in.

Extracted from ``blindpilot_app.py`` so the dialog's UI behaviour can be
changed and reviewed independently. The dialog receives the backend's
display name and the ``announce`` callback as constructor dependencies
rather than importing application globals. Assistive-technology
verification of this dialog is covered by the automated behaviour tests;
per issue #136's agreed exception, no real screen-reader verification is
represented as completed for this extraction.
"""

from __future__ import annotations

from typing import Callable, Optional, Sequence

import sys

import wx

from localization import tr

from questions import Question, QuestionOption

# Dialog margin, matching blindpilot_app.PAD_DIALOG (kept local so this
# module does not import the application module).
PAD_DIALOG = 12


def _question_choice(option: QuestionOption) -> str:
    """One answer as a single line, because that is how it is read aloud.

    A colon rather than a dash: the descriptions have dashes of their own, and
    two kinds of dash in one line is a sentence nobody can follow by ear.
    """
    if not option.description:
        return option.label
    return f"{option.label}: {option.description}"


class QuestionDialog(wx.Dialog):
    """A backend's own mid-run question, asked as a dialog.

    Every backend BlindPilot drives can stop a turn to ask something, and all
    four ask the same shape of question: some text, a short list of answers,
    and permission to type one of your own instead. That last one is the
    "Other" every one of their tools tells the model not to write itself, and
    it is offered here as the final choice in each list: picking it opens a
    text box underneath.

    A question that takes one answer gets radio buttons, one that takes several
    gets a checked list. A question with no choices at all (a secret, a sudo
    password, a clarification) is only the text box, shown from the start. Esc
    leaves the question unanswered, which each adapter reports to its backend
    in whatever way that backend understands.
    """

    OTHER = "Other: type your own answer"
    # Said for a "pick as many as you like" question with nothing checked.
    NONE = "None of these"  # sent to the agent in English

    def __init__(
        self,
        parent: wx.Window,
        backend_display_name: str,
        questions: Sequence[Question],
        *,
        announce: Callable[[str], None],
        ended_turn: bool = False,
    ):
        multiple_questions = len(questions) > 1
        title = (
            tr("{backend} questions", backend=backend_display_name)
            if multiple_questions
            else tr("{backend} question", backend=backend_display_name)
        )
        super().__init__(
            parent,
            title=title,
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._announce = announce
        # Questions the person has been to. Send answers asks once about any
        # other: a radio list starts with its first choice chosen, so one Enter
        # used to send answers to questions nobody had read. It opens on the
        # first, which a Mac does not report.
        self._reached: set[int] = {0}
        self._questions = list(questions)
        self._pickers: list[Optional[wx.Window]] = []
        self._texts: list[wx.TextCtrl] = []
        self._labels: list[wx.StaticText] = []
        self._previews: list[Optional[wx.TextCtrl]] = []
        pad = self.FromDIP(PAD_DIALOG)
        # The typed answer sits one dialog margin further in than its
        # question, so it reads as belonging to it.
        indent = 2 * pad
        wrap = self.FromDIP(560)

        sizer = wx.BoxSizer(wx.VERTICAL)
        # Long question sets scroll: the questions live in a scrolled
        # window between the intro and the buttons, so every question and
        # action stays reachable however many questions there are.
        self._scroll = wx.ScrolledWindow(self)
        # Sideways too: a radio list cannot wrap a long answer.
        self._scroll.SetScrollRate(20, 20)
        questions_sizer = wx.BoxSizer(wx.VERTICAL)
        self._scroll.SetSizer(questions_sizer)
        # A question asked through the backend's own tool holds the turn open
        # while this dialog is up; one only written into the answer does not,
        # because the turn is already over. Saying "paused" for the second
        # would be telling somebody their turn is still running when it has
        # finished, and the answer they type starts a new one.
        if ended_turn:
            opening = (
                tr(
                    "{backend} ended this turn by asking you these questions.",
                    backend=backend_display_name,
                )
                if multiple_questions
                else tr(
                    "{backend} ended this turn by asking you a question.",
                    backend=backend_display_name,
                )
            )
        else:
            opening = (
                tr(
                    "{backend} has paused this turn to ask you these questions.",
                    backend=backend_display_name,
                )
                if multiple_questions
                else tr(
                    "{backend} has paused this turn to ask you a question.",
                    backend=backend_display_name,
                )
            )
        intro = wx.StaticText(self, label=opening)
        intro.Wrap(wrap)
        sizer.Add(intro, 0, wx.ALL, pad)

        for index, question in enumerate(questions):
            title = question.question
            if multiple_questions:
                title = tr(
                    "{index} of {count}. {question}",
                    index=index + 1,
                    count=len(questions),
                    question=title,
                )
            if question.header:
                title = f"{title} ({question.header})"
            choices = [_question_choice(option) for option in question.options]
            if question.allow_custom:
                choices.append(tr(self.OTHER))
            picker: Optional[wx.Window]
            if not question.options:
                # Nothing to pick from, so no picker. A RadioBox with "Other" as
                # its only entry starts selected and can never change, so the
                # event that shows the text box never fired and the question
                # could not be answered.
                picker = None
                heading = wx.StaticText(self._scroll, label=title)
                heading.Wrap(wrap)
                questions_sizer.Add(heading, 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)
            elif question.multi_select:
                # A checked list is what a screen reader reads as "check box,
                # not checked" per line, which is what "pick as many as you
                # like" has to sound like.
                heading = wx.StaticText(self._scroll, label=title)
                heading.Wrap(wrap)
                picker = wx.CheckListBox(self._scroll, choices=choices)
                picker.SetName(question.question)
                picker.Bind(wx.EVT_CHECKLISTBOX, self._on_choice)
                questions_sizer.Add(heading, 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)
                questions_sizer.Add(picker, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            else:
                picker = wx.RadioBox(
                    self._scroll,
                    label=title,
                    choices=choices,
                    majorDimension=1,
                    style=wx.RA_SPECIFY_COLS,
                )
                picker.SetName(question.question)
                picker.Bind(wx.EVT_RADIOBOX, self._on_choice)
                questions_sizer.Add(picker, 0, wx.EXPAND | wx.ALL, pad)
            self._pickers.append(picker)

            label = wx.StaticText(
                self._scroll,
                label=tr("&Your answer:") if picker is None else tr("&Your own answer:"),
            )
            # Codex can mark a question whose answer is a secret. Masking it is
            # the whole of what that means here: the transcript already keeps
            # the fact of an answer rather than the answer. A secret box stays
            # one line, where Enter sends; any other answer may run to several
            # lines, so Enter starts a new line and Ctrl+Enter sends it.
            if question.secret:
                entry = wx.TextCtrl(self._scroll, style=wx.TE_PROCESS_ENTER | wx.TE_PASSWORD)
                entry.SetHelpText(tr("Enter sends your answer."))
                # TE_PROCESS_ENTER takes Enter away from the dialog's default
                # button and gives it to the box, so without this the key does
                # nothing whatsoever in the one place a turn waits to be let go.
                entry.Bind(wx.EVT_TEXT_ENTER, self._on_text_enter)
            else:
                entry = wx.TextCtrl(self._scroll, style=wx.TE_MULTILINE | wx.TE_RICH2)
                entry.SetMinSize(self.FromDIP(wx.Size(-1, 70)))
                entry.SetHelpText(tr("Enter starts a new line. Ctrl+Enter sends your answer."))

                def _answer_key(event: wx.KeyEvent, box: wx.TextCtrl = entry) -> None:
                    self._on_answer_key(event, box)

                entry.Bind(wx.EVT_KEY_DOWN, _answer_key)
            entry.SetName(tr("Your answer to {question}", question=question.question))
            label.Show(picker is None)
            entry.Show(picker is None)
            questions_sizer.Add(label, 0, wx.LEFT | wx.RIGHT, indent)
            questions_sizer.Add(entry, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, indent)
            self._labels.append(label)
            self._texts.append(entry)

            # Some options carry a preview: what picking that one would
            # mean, as a mock-up or a sketch. It follows the choice, so it
            # sits under the answer box and is refilled as the choice moves.
            preview: Optional[wx.TextCtrl] = None
            if any(option.preview for option in question.options):
                questions_sizer.Add(
                    wx.StaticText(self._scroll, label=tr("Pre&view:")),
                    0,
                    wx.LEFT | wx.RIGHT,
                    indent,
                )
                preview = wx.TextCtrl(
                    self._scroll, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP
                )
                preview.SetName(tr("Preview for {question}", question=question.question))
                preview.SetMinSize(self.FromDIP(wx.Size(520, 110)))
                questions_sizer.Add(preview, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, indent)
            self._previews.append(preview)

        self._update_previews()
        sizer.Add(self._scroll, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        ok = self.FindWindowById(wx.ID_OK)
        if isinstance(ok, wx.Button):
            ok.SetLabel(tr("&Send answers") if multiple_questions else tr("&Send answer"))
        cancel = self.FindWindowById(wx.ID_CANCEL)
        if isinstance(cancel, wx.Button):
            cancel.SetLabel(tr("&Do not answer"))
        if buttons is not None:
            sizer.Add(buttons, 0, wx.EXPAND | wx.ALL, pad)
        self.SetSizer(sizer)
        self._scroll.FitInside()
        self.Fit()
        size, display = self.GetSize(), wx.GetDisplaySize()
        if size.GetHeight() > display.GetHeight() or size.GetWidth() > display.GetWidth():
            size.DecTo(display)
            self.SetSize(size)

        self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        if self._pickers:
            # Placed first: until then every question is at the same spot.
            self._scroll.Layout()
            self._scroll.Bind(wx.EVT_CHILD_FOCUS, self._on_child_focus)
            self._picker_or_text(0).SetFocus()
            if sys.platform.startswith("linux"):
                # GTK opens on the default button unless radio buttons get focus once shown.
                wx.CallAfter(self._focus_first)
        self.CentreOnParent()

    def _on_child_focus(self, event: wx.ChildFocusEvent) -> None:
        event.Skip()
        # By place on the screen: focus in a radio list is reported for the
        # native button inside it, which wx does not tie back to the list.
        corner = event.GetWindow().GetScreenRect().GetTopLeft()
        for index, picker in enumerate(self._pickers):
            if any(
                window is not None and window.IsShown() and window.GetScreenRect().Contains(corner)
                for window in (picker, self._texts[index])
            ):
                self._reached.add(index)

    def _focus_first(self) -> None:
        if self:
            self._picker_or_text(0).SetFocus()

    def _picker_or_text(self, index: int) -> wx.Window:
        """The control that answers question `index`: its picker, or its box."""
        picker = self._pickers[index]
        return self._texts[index] if picker is None else picker

    def _picked(self, index: int) -> list[int]:
        """Which entries are chosen for one question, by position in its list.

        By position rather than by what the line says: the line is
        "label — description", and a label with a dash of its own in it would
        not survive being taken apart again.
        """
        picker = self._pickers[index]
        if isinstance(picker, wx.CheckListBox):
            return list(picker.GetCheckedItems())
        if isinstance(picker, wx.RadioBox) and picker.GetSelection() != wx.NOT_FOUND:
            return [picker.GetSelection()]
        return []

    def _wants_custom(self, index: int) -> bool:
        """Whether a typed answer is wanted: "Other" is chosen, or there is no list."""
        question = self._questions[index]
        if not question.options:
            return True
        return question.allow_custom and len(question.options) in self._picked(index)

    def _preview_text(self, index: int) -> str:
        """The previews of the options currently picked for one question.

        A single-answer question shows the picked option's preview. A
        multi-select question shows every picked option's preview, each
        labelled with its option and separated from the next, so the
        consequences of each selection can be reviewed together. "Other"
        and a question with nothing picked have none, and the box reads
        empty rather than keeping the last option's preview under a
        different choice.
        """
        question = self._questions[index]
        picked_previews = [
            question.options[picked]
            for picked in self._picked(index)
            if picked < len(question.options) and question.options[picked].preview
        ]
        if question.multi_select:
            return "\n\n".join(f"{option.label}: {option.preview}" for option in picked_previews)
        return picked_previews[0].preview if picked_previews else ""

    def _update_previews(self) -> None:
        for index, preview in enumerate(self._previews):
            if preview is not None:
                preview.ChangeValue(self._preview_text(index))
                preview.SetInsertionPoint(0)

    def _on_choice(self, event: wx.CommandEvent) -> None:
        """Show the text box as soon as "Other" is chosen, and say so."""
        event.Skip()
        self._update_previews()
        chosen = event.GetEventObject()
        self._reached.update(i for i, picker in enumerate(self._pickers) if picker is chosen)
        changed = False
        for index in range(len(self._questions)):
            wanted = self._wants_custom(index)
            if wanted == self._texts[index].IsShown():
                continue
            self._labels[index].Show(wanted)
            self._texts[index].Show(wanted)
            changed = True
        if not changed:
            return
        self.Layout()
        self._scroll.FitInside()
        for index in range(len(self._questions)):
            if self._texts[index].IsShown() and not self._texts[index].GetValue():
                # Focus stays on the choice control; the announcement names
                # the question and says how to reach its custom-answer field.
                self._announce(
                    tr(
                        "Your own answer for {question}. Tab to the Your own answer field to type it.",
                        question=self._questions[index].question,
                    )
                )
                break

    def _on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
            return
        event.Skip()

    def _answered(self) -> bool:
        """Whether every question has an answer, saying what is missing if not.

        Focus lands on the question that is short, so the next keystroke goes
        somewhere useful rather than leaving the person to find it.
        """
        for index, question in enumerate(self._questions):
            if self._wants_custom(index) and not self._texts[index].GetValue().strip():
                self._announce(tr("Error: type your own answer, or pick one of the choices"))
                self._texts[index].SetFocus()
                return False
            if not self._chosen(index):
                self._announce(
                    tr("Error: {question} has no answer yet", question=question.question)
                )
                self._picker_or_text(index).SetFocus()
                return False
        return True

    def _ready_to_send(self) -> bool:
        """Whether Send answers may go: all answered, and none by default unread.

        The first press on a question nobody has been to says what would be
        sent for it and moves there; pressing again sends it.
        """
        if not self._answered():
            return False
        for index, question in enumerate(self._questions):
            # A checked box or a typed answer is the person's own doing.
            if (
                index in self._reached
                or self._texts[index].GetValue()
                or (question.multi_select and self._picked(index))
            ):
                continue
            self._reached.add(index)
            self._picker_or_text(index).SetFocus()
            self._announce(
                tr(
                    "You have not been to {question} Its answer is {answer}. Press Send answers again to send it.",
                    question=question.question,
                    answer=", ".join(
                        tr(one) if one == self.NONE else one for one in self._chosen(index)
                    ),
                )
            )
            return False
        return True

    def _on_ok(self, event: wx.CommandEvent) -> None:
        """Refuse a half-filled answer rather than send the backend a blank."""
        if self._ready_to_send():
            event.Skip()

    def _on_text_enter(self, _event: wx.CommandEvent) -> None:
        """Enter in the answer box sends it, the way it does in the prompt."""
        if self._ready_to_send():
            self.EndModal(wx.ID_OK)

    def _on_answer_key(self, event: wx.KeyEvent, box: wx.TextCtrl) -> None:
        """Ctrl+Enter sends a multiline answer; Shift+Enter writes a plain "\n".

        Plain Enter is the control's own: a new line. Shift+Enter is written
        rather than skipped because the rich edit control inserts a vertical
        tab (\x0b) for it, which would go out in the answer as-is.
        """
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if (event.CmdDown() or event.ControlDown()) and not event.AltDown():
                self._on_text_enter(event)  # type: ignore[arg-type]
                return
            if event.ShiftDown() and not event.CmdDown() and not event.ControlDown():
                box.WriteText("\n")
                return
        event.Skip()

    def _chosen(self, index: int) -> list[str]:
        """The answers picked for one question, with "Other" resolved to text."""
        question = self._questions[index]
        answers: list[str] = []
        positions = self._picked(index) if question.options else [0]
        for position in positions:
            if position < len(question.options):
                # The backend wants its own label back, not the line the
                # dialog drew from it.
                answers.append(question.options[position].label)
                continue
            typed = self._texts[index].GetValue().strip()
            if typed:
                answers.append(typed)
        if not positions and question.multi_select and question.allow_custom:
            answers.append(self.NONE)
        return answers

    def answers(self) -> list[list[str]]:
        """One list of answers per question, in the order they were asked."""
        return [self._chosen(index) for index in range(len(self._questions))]

    def apply_remote_answers(self, groups: Sequence[Sequence[str]]) -> bool:
        """Fill the dialog from answers chosen on another computer.

        ``groups`` is what a remote controller sends: one list per
        question, of option labels, plus typed text for an answer that is
        not one of the options. Matching is by label, like answers()
        reports them. Returns False, leaving the dialog untouched in the
        failing question, when a group count differs, a label matches no
        option and typed answers are not allowed, or a single-answer
        question is handed more than one pick.
        """
        if len(groups) != len(self._questions):
            return False
        for index, question in enumerate(self._questions):
            picked: list[int] = []
            typed: list[str] = []
            for answer in groups[index]:
                match = next(
                    (
                        position
                        for position, option in enumerate(question.options)
                        if option.label == answer
                    ),
                    None,
                )
                if match is not None:
                    picked.append(match)
                elif question.allow_custom or not question.options:
                    typed.append(answer)
                else:
                    return False
            if question.options and not question.multi_select and len(picked) + bool(typed) > 1:
                return False
            picker = self._pickers[index]
            if isinstance(picker, wx.CheckListBox):
                for position in range(picker.GetCount()):
                    picker.Check(position, position in picked)
                if typed and question.allow_custom:
                    picker.Check(len(question.options), True)
            elif isinstance(picker, wx.RadioBox):
                if picked:
                    picker.SetSelection(picked[0])
                elif typed and question.allow_custom:
                    picker.SetSelection(len(question.options))
            if typed:
                self._texts[index].SetValue("; ".join(typed))
        for index in range(len(self._questions)):
            wanted = self._wants_custom(index)
            self._labels[index].Show(wanted)
            self._texts[index].Show(wanted)
        self.Layout()
        self._scroll.FitInside()
        return True
