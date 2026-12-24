# Comparing BlindPilot 0.80.1 with The Chat Place

Compared BlindPilot 0.79.11 with [AIChat main at 2747873](https://github.com/TheIdeaPlace/AIChat/tree/2747873) on 23 December 2026: the 30 commits since the [previous comparison](aichat-parity-0.6.7.md), and the [0.6.8 notes](https://github.com/TheIdeaPlace/AIChat/blob/2747873/release-notes/v0.6.8.md).

## What changed

- **Usage and Spending** (#970, #976). `usage_dialog.py` asks every installed backend for the lines Session Status already gave for one. The Chat Place keeps old reports and spends a short message to refresh Claude's. BlindPilot reads each backend live without a turn, so nothing is stored and the list says when it was read.
- **API spending** (#960). BlindPilot had the same fault: the first API-credits turn of a subscription conversation counted its whole earlier cost. A new process now starts from the `cost-state` record Claude Code wrote in the transcript. Cost spent after a turn's last result is not settled separately.
- **Console paste** (#926). `console_paste.py`, in the Prompt and in Chat's message box. The recognition rules are adapted from The Chat Place (MIT licence).
- **Express** (#968, #971). A context menu, links, code blocks, and Delete to close a tab. A closed tab's conversation stays in Recent Conversations. Deleting a conversation permanently is not offered; BlindPilot never deletes an agent's files.
- **Preferences** (#939). Four tabs.
- **Questions** (#943, #946). BlindPilot keeps the first choice selected, because its remote answers and previews follow it, and asks before sending a question nobody has been to. An empty checked list answers "None of these" where a typed answer is allowed.
- **Refused Codex messages** (#928). A message refused before the turn began returns to the prompt with its files. One stopped by a usage limit is still held and sent again.

## Already covered

- Stop does not say the turn failed (#915).
- The portable copy updates itself, says why when it cannot, and names the new version afterwards (#747, #955).
- Inline code is listed as a file only when that file exists, and never when it holds a space (#253).
- Express counts only the tabs its filter shows (#908).

## Not taken

- The Chat Place's own list control (#876, #937, #954), its main window access keys (#933) and its Sound Tutorial fix (#957) belong to its window.
- Refusing a `claude` that is a script (#929). BlindPilot runs such wrappers on purpose.
- Changing one member of an agent conversation from the whole (#904). In BlindPilot each member is a tab with its own settings.
- Month-first dates (#976). Reset times keep the order Session Status uses, with the weekday and the time left.
- The numbered browser walkthrough in the user guide (#935).

## Verification

Tests: `tests/test_usage_dialog.py`, `tests/test_console_paste.py`, `tests/test_api_credits.py`, `tests/test_question_dialog.py`, `tests/test_express.py` and `tests/test_preferences_dialog.py`, run on Windows, macOS and Linux. Focus in the question dialog and the Preferences tabs was driven with real keys on Linux under GTK. Usage was read from real accounts on Windows. None of the new windows has been heard with NVDA, JAWS or VoiceOver yet.
