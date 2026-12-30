# Comparing BlindPilot 0.85.0 with The Chat Place

Compared BlindPilot 0.84.1 with AIChat 0.6.9 and 0.7.0 on 30 December 2026: the 212 commits since the [previous comparison](aichat-parity-0.6.8.md), both release notes, and its user guide. The guide's sections on the window, GitHub Copilot, Windows sandbox setup, updates and troubleshooting were only skimmed.

## What changed

- **Topics.** `topics.py`. Each topic is an agent conversation of its own, so branching and rewinding cannot cross topics.
- **Favorite messages.** `favorites.py`. Favorite chats were already covered by pinned conversations.
- **Queued messages.** Edit and Send Next.
- **Customize Keyboard Shortcuts.** `shortcuts.py`. The keys tied to focus and tabs (Enter, Escape, Tab, F6, Ctrl+1 to Ctrl+9) stay fixed.
- **Sounds.** Five more events and Hear and Change Sounds, which does the work of its Sound Tutorial.
- **Backup Schedule.** `backup_schedule.py`.
- **Session List Columns.** `line_parts.py`, for Recent Conversations and Express.
- **Chat Options.** `session_options.py`: instructions and output style. Run as agent and more folders were there already.
- **Auto Approvals.** Listed in Decisions.
- **Codex defaults, sign-in address, organization repositories, cache share, Escape as No.**

## Already covered

- One view of every agent's usage, moving between a plan and API credits in one conversation, hand-offs between agents, saved prompts, Send and Save as Prompt, session filters, Express, kept transcripts and no notification while the app is in front.
- Check Backup: restoring reads a backup back and shows what it holds before anything changes.
- Mute All Sounds: Play Sound Cues, which can now have a key.

## Not taken

- Encrypted backups. They need an encryption library BlindPilot does not ship. The Backup Schedule notes say the files are not encrypted.
- The gallery of shared sound schemes, which is that project's own service. Sound packs can be imported from a file.
- Sounds for list edges, topics, changed files and retries.
- Choosing the parts of each message line. Message times can be turned on in Options.
- Exporting many chats and restoring only some chats from a backup were not compared in detail.

## Verification

Unit tests for each feature, run on Linux. With real Claude Code 2.1.358 and Codex accounts: a new topic does not know what the first one was told, and going back does; instructions are followed and stop when removed. None of the new windows has been heard with NVDA, JAWS, VoiceOver or Linda, and nothing here has run on Windows or macOS yet.
