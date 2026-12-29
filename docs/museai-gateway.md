# Muse.ai gateway integration

Contracts checked on 2026-10-08 against muse-cli 0.3.2, the current Muse.ai web client, and read-only account calls. This is the consumer personal agent, separate from Muse Code.

The [official connector guidelines](https://muse.ai/platform/docs) describe exposing a developer's API or MCP tools to Muse. They do not document a consumer-account client SDK. [Meta's Sentinel description](https://research.meta.ai/blog/security-and-safety-for-ai-agents-our-approach-with-muse) explains that approval requests and decisions travel directly between the client and Sentinel, independently of chat messages.

The [muse-cli command implementation](https://github.com/nikships/muse-cli/blob/ebcb6310432ad2d39927bcb59e686330b0538310/src/muse_cli/cli.py) has named feed and idea commands. Its [route table](https://github.com/nikships/muse-cli/blob/ebcb6310432ad2d39927bcb59e686330b0538310/src/muse_cli/routes.json) exposes the other account controls through `raw`.

| View or action | Command or gateway method | Result |
| --- | --- | --- |
| Approvals | `raw egress.approvals` | `pending_approvals`, `recent_approvals`; legacy `pending`, `recent` |
| Decide approval | `raw egress.approval.decide --param approval_id=ID --body JSON` | Sentinel decision |
| Schedules | `raw tasks.list` | `schedules`, `invalid` |
| Feed | `raw feed.list` | `days`, each containing `editions` and `units` |
| Ideas | `raw api.idea-cards.list` | `sections`, each containing `cards` |
| Idea details | `idea ID` | `card`, including content and items |

Raw commands retain the `{ok, result}` envelope; named commands unwrap it. Approval display fields contain the purpose, scope, permission question, and labelled detail rows. Pending approvals are preferred whenever that field exists, even when empty.

The [official web client](https://muse.ai/_next/static/chunks/290qftk9d6y1e.js) sends `approval_id` in both the URL and JSON body. BlindPilot supports only `{"approval_id":"ID","decision":"allow_once"}` and `{"approval_id":"ID","decision":"deny"}`, with an optional reason. It respects supplied decision options and never creates persistent grants or changes Sentinel settings. No real decision was sent while verifying this integration.

The [muse-cli receiver](https://github.com/nikships/muse-cli/blob/ebcb6310432ad2d39927bcb59e686330b0538310/src/muse_cli/gateway.py) in 0.3.2 parses each decrypted Noise payload as a complete protobuf response, ignoring multipart metadata. Live approval replies exceeded one frame and failed with `DecodeError: Wire format was corrupt`. Joining fragments by chunk ID and index fixed the reads. BlindPilot supplies a version-gated `sitecustomize.py` through the child process's `PYTHONPATH`, and packages that file as data. Other client versions and other backend processes are unchanged. Tests cover interleaved fragments, ordering, conflicting duplicates, invalid metadata, and receive limits.

## Item actions

Actions were checked against the current [Feed UI](https://muse.ai/_next/static/chunks/3ep074oas981g.js), [Ideas helper](https://muse.ai/_next/static/chunks/06hglssbbp-ui.js), [Schedules UI](https://muse.ai/_next/static/chunks/3msqhly_4tqp0.js), [Goals helper](https://muse.ai/_next/static/chunks/2ctf3jfcf-jgs.js), and [route resolver](https://muse.ai/_next/static/chunks/3tq33mfknv4ah.js). IDs consumed by path templates are removed from wire bodies, except the idea execute helper and Sentinel decision contract which explicitly repeat their IDs in the body.

| Action | Method and path parameter | Body |
| --- | --- | --- |
| Run idea | `api.idea-cards.execute`, `ideaCardId` | `ideaCardId`, `mode: "full"` or `mode: "selectedItems"` and `itemIds` |
| Run feed idea | Same idea execute method; `idea_action.idea_id` supplies the ID | Same as above |
| Run schedule now | `tasks.run`, `job_id` | `{}` |
| Read schedule runs | `tasks.runs` | GET query `job_id`, `limit: 100`, supplied using raw `--body` |
| Read goal | `goals.get`, `id` | None |
| Edit or change goal status | `goals.update`, `id` | `title`, `description`, or `status` |
| Delete goal | `goals.delete`, `id` | None |
| Accept/dismiss goal suggestion | `goals.suggestions.decide`, `goal_id`, `suggestion_id` | `decision: "accepted"` or `"dismissed"` |

Idea execution is successful only for `queued` or `accepted`; its optional `chat.session_id`/`sessionId` identifies the chat to open. Goal IDs use `goal_id` or `id`; suggestion IDs use `suggestion_id`, `suggestionId`, or `id`, with title and summary in nested `idea`. Accepting a suggestion executes it. Goal status values are `active`, `paused`, `completed`, and `retired`. Child goals are included recursively in the list.

Schedule runs contain time, status, result summary, and errors, not a chat ID. Only schedules explicitly targeting `main` open the main conversation after Run now. The child-process compatibility hook registers the current `tasks.run` route because upstream 0.3.2 predates it. It never retries an execution automatically; on an uncertain response, check history/status before running again.

Feed article links come from `body_md`; social links use `attachment.social_embed_url`. The official Discuss action quotes a feed item and focuses the composer without sending. Upstream CLI `send` does not expose the quote target, so BlindPilot prepares an editable prompt with the item's full readable details in main chat. Sending remains the user's choice. Native Run selections default omitted `selectable`, `isSelected`, and schedule `enabled` flags as the web client does.

Read-only account calls verified goal details, article links, and schedule run history. Execution and mutation tests use mocked gateway replies; no real idea, schedule, or suggestion was started and no goal was changed during verification.

These internal endpoints are unversioned. Unsupported or unreadable responses are reported as errors rather than empty lists. Views show the current gateway page; paging through older feed and idea results is deferred. Schedule editing through a dedicated form, persistent grants, and outgoing large-message fragmentation are outside this change.

## Live status

The web client's working line ("Fetching release", "Searching") comes from `agent.status` events on `chat.subscribe`: `activity_code` (`online`, `working`, `responding`, `needs_approval`), `activity_text`, optional `activity_emoji`, and `session_id`. The [web client](https://muse.ai/_next/static/chunks/38ncahz8xtg74.js) subscribes with `{after_stream_seq, after_chat_event_seq, capabilities: ["chat_cancel", "delta_stream", ...], session_id}`, adding `session_id` for side chats. muse-cli 0.3.2's `watch` sends `capabilities: {}` without a session and prints only after the stream ends, so it never showed side-chat activity. Verified live on 2026-10-08: with the web client's parameters, both side chats and the main chat stream their activity text while the agent works.

During a turn, BlindPilot runs `muse-cli watch` with `BLINDPILOT_MUSEAI_WATCH=<chat id>`; the compatibility hook then subscribes as the web client does and prints each event line as it arrives. Activity text for the turn's chat goes on the status line and the live step row; `online` is skipped. If the stream ends early, the history-based step count takes over again. The watcher ends with the turn.

The web client's Activity panel is a second subscription on the same connection: `activity.subscribe` with `{capabilities: ["ACTIVITY_FEED_GOALS"]}` (verified live on 2026-10-09). It then delivers `activity.updated` events for the whole account as work happens. Each carries one task: `message_id` (`activity_thread:<id>`), `title`, `status_title` ("Running commands", "Finished activity"), `subtitle` (what it is doing now), `timestamp`, and `details` with `activity_thread_agent_id` (the chat's agent) and `goal_actions`, one per tool call: `id`, `kind` (`tool_call`), `status` (`SUCCESS` when done), `title` ("Deleted /home/hatch/workspace/bp-test.txt"), `subtitle`, and `report`, whose first backquoted span is the command ("Executed `rm -f ...` in `/home/hatch`"). Every event repeats the whole task, so a client keeps what it has shown per task and per call. The saved `activity.list` log is not the same thing: it lags, and a web search seen live never appeared in it. The compatibility hook's watcher opens both subscriptions; BlindPilot keeps only tasks whose agent is one seen in the turn's chat, and turns each task, step and call into a conversation row as it arrives. `delta.message_done` on the chat stream carries each finished message's text in `transcript.messages[].content[]` (`type: "text"`), so status messages reach the conversation without waiting for a history read.

## Messages and the end of a turn

Checked on 2026-12-23 against muse-cli 0.3.35 with read-only history of 18 chats and two test messages in a side chat.

- `metadata.message_kind` is `commentary` for what the agent says before the work ("Let me look"). It is never the answer, but `muse-cli send --wait` returns it, because it returns the first finished message.
- `reply_to_message_id` says nothing about whether a message answers. Half of all agent messages carry one, final answers included.
- A message being written has text but no `status`, and keeps its `seq` when it is finished. A notice such as `connection_link_followup` never gets a `status`.
- `agent.status` with `activity_code: online` means the agent has nothing left to do. It is also sent when a subscription starts on an idle chat.
- Files and pictures are `delta.presentation` events with `kind` `file` or `image` and the name in `display_text`. Other kinds (`browser_task`, `navigation`, `pairing_launcher`) are controls of the web client.
- `chat.history` returns at most 200 events, whatever `limit` says.
- muse-cli percent-encodes `--param` values itself.
- An outgoing message is one Noise frame, so at most 65,535 bytes. Messages too long for a Windows command line go through standard input with `BLINDPILOT_MUSEAI_STDIN` set.

## Voice calls

`museai_call.py` runs muse-cli's own bridge (`muse_cli.bridge`) for one call, through the compatibility hook: `muse-cli watch` with `BLINDPILOT_MUSEAI_CALL=1`. It sends `voice_call_start` and `voice_call_stop` as JSON lines and reads `voice_call` events. The bridge opens only the call connection; it does not read or change chats. Closing its input hangs up. The hook moves requests off standard input first, because a blocking read there keeps numpy from loading on Windows. Checked on 2026-12-23 with muse-cli 0.3.35 in real calls: a recorded question went up and Muse answered it, about 2 to 4 seconds after it was asked.

`uv tool upgrade` removes packages the tool's receipt does not list, so an extra added by the bridge itself is gone after every update, even one with nothing new. BlindPilot therefore runs `uv tool install "muse-cli[voice]"` before the first call when the receipt names plain `muse-cli`. An upgrade during a call fails on the loaded libraries and leaves voice support broken, so BlindPilot does not update muse-cli then.

The chat's history cannot show a call as it happens. Measured on 2026-12-23: the user's message reached history and stream within 0.2 seconds of the end of speech, but the answer entered history only when it had been spoken in full, 16 seconds after its first word. The chat stream carries it as `delta.text_append` events (`message_id`, `message_seq`, `text`), one phrase about every 1.3 seconds, each beginning with its own space, then `delta.message_done`, whose `message_seq` is higher than that of the pieces. The user's words come as `message.user`, sent twice with the same `seq`. An answer the user interrupts gets no completed `message_done`; history marks it `interrupted`.

## Files, replies, Stop and the other account areas

Checked on 2026-12-28 with muse-cli and the web client's scripts, in temporary side chats that were deleted afterwards.

- **Files:** `fs.write` takes `path` (relative; an absolute path is refused), `data_base64`, `overwrite`, `append` and `create_parent`. One outgoing frame is at most 65,535 bytes, so the compatibility hook uploads 40,000-byte pieces to `workspace/user/files/`, then adds `{type: "file_ref", mime_type, path, filename}` to the items of `chat.stream`. History repeats each file as a text line such as `[file:text/plain workspace/...]` and in `metadata.attachments`; BlindPilot shows the name instead of the line.
- **Replying to a message:** `in_reply_to` on `chat.stream`. The sent message then has that `reply_to_message_id`.
- **Stop:** `chat.cancel` with `{session_id}` for a side chat and `{}` for the main chat. It answers `{cancelled, message_id}` without the `{ok, result}` envelope. BlindPilot does not send it during a voice call.
- **Voice:** `voice.active_voice.save` with `{voice_id, source: "settings"}`.
- **Feed:** `feed.prompt.update` with `{prompt}`, and `feed.regenerate` with `{}`.
- **An expired sign-in:** a read runs again after BlindPilot renews the sign-in. A change never does. A message is sent again only when the chat shows it never arrived.
- **Too many requests:** the gateway answers `status=429`. BlindPilot says so and does not retry by itself.
- `chat.delete_message` was refused on the test account (403, "chat.delete_message is disabled"). `chat.delete_turn` works.

`museai_features.py` holds the lists for chats, search, messages, files, activity, connected services, Spaces, devices, mail, people, travelers, voices and the account. They use muse-cli's own commands wherever one exists.

Read live: every list except mail, because the account has no mailbox. Changed live: sending, attaching, replying, stopping, pinning, archiving, marking as read, deleting a message with its answer, and saving the voice already in use. Spaces, travelers and connected people were empty, so their actions are tested only against stand-in answers, as are feed changes, schedule changes, signing in to a service again, waking the computer and the data export.

Not offered: connecting a new service or disconnecting one, which the web client does in the browser, and Muse's avatar pictures.
