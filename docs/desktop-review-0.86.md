# Desktop comparison for BlindPilot 0.86.0

The review covered [FastChat 0c506bb](https://github.com/masonasons/FastChat/tree/0c506bb0f24fed4b46f0a0dece9a6ef897350f2c) and [AIChat 34be2ae](https://github.com/TheIdeaPlace/AIChat/tree/34be2ae3fef9f09ef53fa4e9689c15d5b9e53a5a). Both revisions matched the upstream default branches at release preparation. This extends the [earlier FastChat review](fastchat-desktop-review.md).

## FastChat

- **Follow-up questions.** DeepSeek needs the reasoning from previous turns in thinking mode. BlindPilot saves it separately. If an older conversation lacks it, Chat explains the fallback once. Tool loops preserve provider-specific reasoning and signatures.
- **Claude.** Chat uses model output limits, supports thinking and prompt caching where available, and gives long non-streaming replies more time.
- **Reading.** Stopped and failed replies keep their partial text and status. Chat can read sentences as they arrive, play the existing sound cues, copy one code block and request a short title. Automatic titles are off by default.
- **Models and usage.** Search Models filters the provider’s catalog. Ctrl+F9 offers thinking levels the model supports. Ctrl+I and message details expose reported usage. Chat remembers the compaction threshold. Account reports include DeepSeek balances. Ollama connection failures explain where to check.
- **Claude Code.** Permissions identify the requesting subagent when known. Compaction summaries are available to read.

## AIChat

- **Claude Code.** Connected tools can present a form, confirmation or web address. BlindPilot checks the address and shows the host. Cancellation withdraws a pending question. Sign-in warnings, retries, fallback models, permission changes, saved memories and tool connection failures use existing announcements. Session Status shows context categories when available.
- **Projects.** New worktrees offer the current checkout or a freshly fetched default branch. Changed Files outside Git uses the edits Claude Code or Codex reported. The short summary leaves the answer at the end of the list. Chat Permissions distinguishes project rules affected by folder trust.
- **Keyboard.** Linux now handles shifted number shortcuts, including customized bindings.
- **Remaining difference.** BlindPilot does not expose a session-management MCP server to Claude skills such as `/wrap`. The user can still search, hide and reopen conversations through Recent Conversations.

## Verification

The provider tests use recorded shapes and simulated responses. They do not establish that a particular paid account can use a model. A separate Linux test updated Codex from 0.157.1 to 0.180.0 in an isolated home directory.

Orca speech logs on Linux confirmed English, Italian and Polish output for the automatic update checkbox, filtered Chat model results, Claude retry notices and Codex connected tool rows. These checks used a virtual display and muted audio. NVDA, JAWS and VoiceOver were not exercised.
