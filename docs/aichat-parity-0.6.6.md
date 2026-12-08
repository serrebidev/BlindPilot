# The Chat Place 0.6.6 parity pass

Compared AIChat 0.6.5/0.6.6 (`release-notes/v0.6.5.md`, `release-notes/v0.6.6.md`)
with BlindPilot at `294d993` (0.68.3). BlindPilot is a tab GUI, not one session
list, so each idea is adapted to tabs. Owner-skipped upstream items stay skipped:
Fable usage-credits ask (#724/#745), build info in About (#735), end-of-list
sound, Codex network toggle, summed Claude Code cost, update-dialog stacking,
Linux packaging.

## Verdicts

1. **Express — Built.** No tab overview existed; background notifications
   (`_notify_if_away`) and Recent Conversations do other jobs. New modal list of
   Agent tabs (name, backend, needs you/working/idle, newest line) with a
   summary line, Enter switches, Shift+Enter reads the whole latest reply, R
   replies from a named multiline box (Ctrl+Enter sends, slash commands run
   through that tab's own send path via `deliver()`). Chord is Ctrl+0: Ctrl+1 to
   Ctrl+9 already jump to tabs and both menus are at their tested 10-item
   ceiling, so Express is chord plus Help text, no new menu item. Pressing
   Ctrl+0 again (or Escape) returns to the exact previous focus and prompt
   draft. Agent tabs only; Chat mode says so.
2. **About models — Built, adapted.** ModelDialog already listed probe models
   with Claude alias versions ("opus: Opus 5.5") and an editable box. Added a
   shared About models dialog (from ModelDialog and from New Session, for the
   backend the new session will use): every offered model with purpose where
   known, version, effort levels, and API-credits price from `api_credits`
   tables. "Use selected model" and "Refresh model list" (re-probes off the GUI
   thread, sends nothing) are buttons. Older Claude versions appear in About and
   are selectable through Use. Per-model effort levels come from Codex's catalog
   (`supported_reasoning_levels`, previously flattened away); other backends
   offer their flat list, and the dialog says changing model keeps the effort
   level, or the backend default applies where the new model does not take it.
3. **Message List Columns — Skipped.** BlindPilot's responses list rows are
   paragraph segments split by `markdown_rows`, not whole messages; rows carry
   no sender, cost or time to reorder. Sender cues exist only in copied
   transcripts (`_TRANSCRIPT_CUES`). Nothing to configure without inventing
   per-message metadata the rows do not have.
4. **Multiline answer boxes — Built.** QuestionDialog's own-answer box becomes
   multiline for non-secret questions (Enter new line, Ctrl+Enter sends);
   secret answers keep the single-line Enter-sends box. PermissionDialog's
   reason box (Deny reason and plan note) becomes multiline the same way, with
   Ctrl+Enter taking the dialog's safe default button.
5. **Answer with nothing waiting — Built, adapted.** BlindPilot has no Answer
   chord (Ctrl+Shift+A is Attach) and written questions are asked automatically
   after a turn. The two bare "nothing pending" spots now say where to reply:
   Pass On the Waiting Reply with nothing held, and cancelling an ended-turn
   question dialog, both point at the Prompt box and at Express (Ctrl+0, R).
6. **Connected tools empty state — Built.** The dialog listed all backends'
   known config files and said only "No MCP servers found". Empty now says no
   tools are set up and where Claude Code, Codex and Copilot tools come from and
   how to add one. Refresh re-reads the files in place and keeps focus on the
   same server when its position moves.
7. **Spoken replies read clean — Built.** `markdown_rows` already stripped
   markdown from row labels. Added `spoken_text()` (whole reply as sentences:
   no marks, code blocks as "Code block, Python, 3 lines.", list items as
   sentences, a leading heading closed with a full stop) and used it where a
   completed reply is announced or spoken by the system voice, and in Express.
   Code row labels now say "Code block" too.
8. **List and choice naming — Built.** List names were already label-only;
   hints were separate static text. AgentFileList and Connected tools now also
   set the hint as the list's accessible description (help text). ModelDialog
   labels read "Model for <tab>:" and "Effort for <tab>:", and the current
   model and effort entries are marked "(now)".
9. **Turn ended by Windows — Built.** `process_utils.windows_shutdown_words`
   names STATUS_CONTROL_C_EXIT (0xC000013A, signed or unsigned) in words.
   Applied at the turn-failure messages in the Claude, Codex, Command Code,
   Copilot and Gemini workers/backends. Tool-result exit codes are unchanged.
10. **Shift+Enter line break — Present, extended.** Verified in the Agent
    prompt (`_on_prompt_key`) and Chat's Message field (`chat_panel`): both
    write a plain "\n". The new and touched multiline boxes (question answer,
    permission reason, Express reply, Send Response to Another Tab) write "\n"
    for Shift+Enter the same way.

## Not covered

- Express in Chat mode, and Express sort orders.
- Per-model effort data for backends whose probe reports only a flat list.
- Real screen-reader verification is still needed for every new dialog.
