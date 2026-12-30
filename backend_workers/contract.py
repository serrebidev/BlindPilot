"""Typed inputs and lifecycle promised by the backend worker factory."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Protocol, Sequence

from questions import AskQuestions

if TYPE_CHECKING:
    from computer_dialog import ComputerDrive


class Worker(Protocol):
    """One unstarted turn. ``steer`` returns False when it cannot accept text."""

    def start(self) -> None: ...

    def is_alive(self) -> bool: ...

    def join(self, timeout: float | None = None) -> None: ...

    def cancel(self) -> None: ...

    def steer(self, text: str) -> bool: ...


@dataclass(frozen=True)
class WorkerCapabilities:
    """Behavior the window needs to know before starting a turn."""

    subagents_outlive_turn: bool = False


PermissionCallback = Callable[[str, dict, list], dict]
SubagentCallback = Callable[[str, str, str, str], None]


@dataclass(frozen=True)
class WorkerCallbacks:
    """Turn events retain their provider ordering and existing GUI delivery path."""

    on_session: Callable[[str], None]
    on_started: Callable[[], None]
    on_activity: Callable[[str, str], None]
    on_complete: Callable[[str], None]
    on_failed: Callable[[str], None]
    on_done: Callable[[], None]
    on_question: AskQuestions | None = None
    on_permission: PermissionCallback | None = None
    on_subagent: SubagentCallback | None = None
    on_tasks: Callable[..., None] | None = None
    on_remote: Callable[[dict], None] | None = None
    on_unsolicited: Callable[[], None] | None = None
    on_suggestion: Callable[[str], None] | None = None


@dataclass(frozen=True)
class ClaudeOptions:
    held_for: object = None
    computer: ComputerDrive | None = None
    remote_control: dict | None = None
    fork_source: str = ""
    fork_at: str = ""
    api_key: str = ""
    agent: str = ""
    allow_fable_overage: bool = False
    additional_dirs: tuple[str, ...] = ()
    # What the conversation starts with. Claude Code keeps these when it is
    # resumed whatever it is started with then, so a later change is a `note`
    # beside each message.
    instructions: str = ""
    note: str = ""
    output_style: str = ""


_UNSET = object()


@dataclass(frozen=True)
class CodexOptions:
    compact: bool = False
    attachments: tuple[str, ...] = ()
    # Omitted means the worker chooses the saved Account. None explicitly
    # chooses Codex login, so those two values cannot be merged.
    plan_account: object = _UNSET
    fork_source: str = ""
    fork_at: str = ""
    # An OpenAI key the turn is charged to (API credits); "" uses the login.
    api_key: str = ""
    # The speed tier to run at; "" leaves Codex's own setting alone.
    service_tier: str = ""
    # Skills the message names, as (name, path).
    skills: tuple[tuple[str, str], ...] = ()
    # An app-server request that starts this turn in place of a message:
    # (method, parameters without the thread id).
    request: tuple[str, dict] | None = None
    # A named Codex permission profile in place of the mode's own sandbox.
    profile: str = ""
    # Folders Codex may write in beside the conversation's own (/add-dir).
    additional_dirs: tuple[str, ...] = ()
    # The tab's own instructions, sent with each message.
    instructions: str = ""


@dataclass(frozen=True)
class FreebuffOptions:
    compact: bool = False
    attachments: tuple[str, ...] = ()


@dataclass(frozen=True)
class OpencodeOptions:
    compact: bool = False
    attachments: Sequence[str] = ()


@dataclass(frozen=True)
class HermesOptions:
    compact: bool = False
    remote_url: str = ""
    remote_token: str = ""
    remote_credential: str = "token"
    remote_username: str = ""
    held: object = None
    attachments: Sequence[str] | None = None
    resume_only: bool = False
    session_title: str = ""


@dataclass(frozen=True)
class MuseOptions:
    compact: bool = False
    resume_only: bool = False
    attachments: Sequence[str] | None = None


@dataclass(frozen=True)
class MuseAiOptions:
    follow_after: int | None = None
    # The newest of the user's own messages already in the list.
    user_after: int | None = None
    # Whether the voice call being followed is still on.
    on_call: Callable[[], bool] | None = None
    attachments: Sequence[str] | None = None
    # The message this one answers, quoted above it.
    reply_to: str | None = None


@dataclass(frozen=True)
class CommandcodeOptions:
    compact: bool = False
    additional_dirs: tuple[str, ...] = ()
    allow_session_retry: bool = True
    auto_free_fallback: bool = False
    auto_route: bool = False
    auto_context_tokens: int | None = None


@dataclass(frozen=True)
class GeminiOptions:
    additional_dirs: tuple[str, ...] = ()


@dataclass(frozen=True)
class AntigravityOptions:
    additional_dirs: tuple[str, ...] = ()


@dataclass(frozen=True)
class CopilotOptions:
    additional_dirs: tuple[str, ...] = ()


WorkerOptions = (
    ClaudeOptions
    | CodexOptions
    | FreebuffOptions
    | OpencodeOptions
    | HermesOptions
    | MuseOptions
    | MuseAiOptions
    | CommandcodeOptions
    | GeminiOptions
    | AntigravityOptions
    | CopilotOptions
)


@dataclass(frozen=True)
class WorkerRequest:
    prompt: str | None
    session_id: str | None
    cwd: str
    permission_mode: str
    callbacks: WorkerCallbacks
    options: WorkerOptions
    model: str = ""
    effort: str = ""
