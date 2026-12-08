"""A turn Windows ended is said in words, not as a bare exit code."""

from process_utils import windows_shutdown_words


def test_control_c_exit_unsigned_and_signed():
    unsigned = 0xC000013A
    signed = unsigned - 0x100000000
    for code in (unsigned, signed):
        said = windows_shutdown_words(code, "Claude Code")
        assert said.startswith("Claude Code was closed by Windows")
        assert "restarts or signs out" in said
        assert str(abs(code)) not in said


def test_other_codes_and_non_codes_say_nothing():
    assert windows_shutdown_words(1, "Codex") == ""
    assert windows_shutdown_words(0, "Codex") == ""
    assert windows_shutdown_words(None, "Codex") == ""
    assert windows_shutdown_words(True, "Codex") == ""
    assert windows_shutdown_words("3221225786", "Codex") == ""


def test_claude_ending_note_uses_the_words():
    from claude_worker import ClaudeWorker

    said = ClaudeWorker._ending_note(None, 0xC000013A, "")
    assert "closed by Windows" in said
