"""Silencing one sound cue without silencing the other two.

`sounds_enabled` turns all three off together, which is the right master
switch and stays exactly as it is. But the three are not interchangeable.
Sent and Answer received are one-shots that confirm something happened;
Working is a *loop* that runs for the whole turn. It is therefore both the one
most likely to wear thin over a long fan-out and the only one that says a turn
is still alive without being asked — so wanting the loop gone is not the same
wish as wanting silence, and one switch cannot express both.
"""

from __future__ import annotations

import pytest

import blindpilot_app as app
from earcons import Earcons

# "error" joined these when failure got a cue of its own; it is the one
# without a shipped audio file, using the platform's own error sound.
CUES = [cue for cue, _label, _help in app.SOUND_CUES]
AT_FIRST = {cue: cue not in app._CUES_OFF_AT_FIRST for cue in CUES}


@pytest.fixture
def earcons(monkeypatch, tmp_path):
    """An Earcons that records what it would have played."""
    # Pin the settings the box reads, so the tests describe Earcons and not
    # whatever the developer's own config.json happens to say: a machine
    # with the working cue switched off used to fail the loop-starts test
    # and pass the loop-stays-off test for the wrong reason.
    monkeypatch.setattr(app.SETTINGS, "progress_cue", app.CUE_LOOP)
    box = Earcons(str(tmp_path), settings=app.SETTINGS)
    box.enabled = True
    box.cues = dict.fromkeys(CUES, True)
    played: list[str] = []
    monkeypatch.setattr(box, "_play_once", lambda path: played.append(str(path)))
    box.send = "send.wav"
    box.received = "received.wav"
    box.in_progress = "in-progress.wav"
    box.played = played
    return box


# ----- the setting -----
def test_every_cue_is_on_for_a_fresh_configuration(monkeypatch):
    """Nobody who never opens the menu notices any change."""
    monkeypatch.setattr(app, "_load_config", dict)

    settings = app._Settings()

    assert settings.sounds_enabled is True
    assert settings.sound_cues == AT_FIRST


def test_a_configuration_written_before_this_existed_still_reads(monkeypatch):
    """0.9.0 wrote `sounds_enabled` and no per-cue key at all."""
    monkeypatch.setattr(app, "_load_config", lambda: {"sounds_enabled": False})

    settings = app._Settings()

    assert settings.sounds_enabled is False
    assert settings.sound_cues == AT_FIRST


def test_a_cue_this_version_does_not_know_is_dropped(monkeypatch):
    """A newer version's configuration must not break an older one."""
    monkeypatch.setattr(app, "_load_config", lambda: {"sound_cues": {"send": False, "kazoo": True}})

    settings = app._Settings()

    expected = dict(AT_FIRST)
    expected["send"] = False
    assert settings.sound_cues == expected


def test_the_choice_is_saved_alongside_the_master_switch(monkeypatch):
    written: list[dict] = []
    monkeypatch.setattr(app, "_load_config", lambda: {"backend": "codex"})
    monkeypatch.setattr(app, "_save_config", written.append)
    settings = app._Settings()
    settings.sound_cues["working"] = False

    settings.save()

    expected = dict(AT_FIRST)
    expected["working"] = False
    assert written[-1]["sound_cues"] == expected
    assert written[-1]["sounds_enabled"] is True
    assert written[-1]["backend"] == "codex"


# ----- the cues themselves -----
def test_all_three_play_when_nothing_is_switched_off(earcons):
    earcons.play_send()
    earcons.play_received()

    assert earcons.played == ["send.wav", "received.wav"]


def test_stopping_as_the_unix_player_starts_still_reaps_it(earcons, monkeypatch):
    import threading
    import earcons as sound

    stop = threading.Event()
    calls = []

    class Player:
        def kill(self):
            calls.append("kill")

        def wait(self):
            calls.append("wait")

    def start(*args, **kwargs):
        stop.set()
        return Player()

    monkeypatch.setattr(earcons, "_unix_player", lambda: ["fake-player"])
    monkeypatch.setattr(sound.subprocess, "Popen", start)
    earcons._loop_unix(stop)
    assert calls == ["kill", "wait"]


@pytest.mark.parametrize(("cue", "play"), [("send", "play_send"), ("received", "play_received")])
def test_a_one_shot_is_silent_when_its_own_cue_is_off(earcons, cue, play):
    earcons.set_cues({cue: False})

    getattr(earcons, play)()

    assert earcons.played == []


def test_the_other_cues_are_untouched_by_silencing_one(earcons):
    """The whole point: this is not the master switch under another name."""
    earcons.set_cues({"send": False})

    earcons.play_send()
    earcons.play_received()

    assert earcons.played == ["received.wav"]


def test_the_working_loop_does_not_start_when_its_cue_is_off(earcons):
    earcons._system = "Linux"  # the branch that leaves a thread to look at
    earcons.set_cues({"working": False})

    earcons.start_progress()

    assert earcons._loop_thread is None


def test_the_working_loop_starts_when_its_cue_is_on(earcons):
    earcons._system = "Linux"

    earcons.start_progress()

    assert earcons._loop_thread is not None
    earcons.stop_progress()


def test_silencing_the_working_cue_stops_a_loop_already_playing(earcons):
    """Somebody reaching for that switch means now, not at the end of the turn."""
    earcons._system = "Linux"
    earcons.start_progress()

    earcons.set_cues({"working": False})

    assert earcons._loop_thread is None


def test_the_master_switch_still_wins(earcons):
    """`sounds_enabled` means silence, whatever the individual cues say."""
    earcons._system = "Linux"
    earcons.set_cues(dict.fromkeys(CUES, True))
    earcons.set_enabled(False)

    earcons.play_send()
    earcons.play_received()
    earcons.start_progress()

    assert earcons.played == []
    assert earcons._loop_thread is None


def test_the_answer_still_stops_the_loop_with_every_cue_off(earcons):
    """Otherwise the loop outlives the turn and nothing is left to end it."""
    earcons._system = "Linux"
    earcons.start_progress()
    earcons.set_cues({"received": False})

    earcons.play_received()

    assert earcons._loop_thread is None


# ----- the menu -----
wx = pytest.importorskip("wx")


def test_the_submenu_offers_one_switch_per_cue(frame):
    menu = app.MainFrame._build_sound_cue_menu(frame)
    try:
        items = [item for item in menu.GetMenuItems() if item.GetKind() == wx.ITEM_CHECK]
        more = next(item.GetSubMenu() for item in menu.GetMenuItems() if item.IsSubMenu())
        assert len(items) + len(list(more.GetMenuItems())) == len(CUES)
        labels = " ".join(item.GetItemLabelText().lower() for item in items)
        for word in ("sent", "working", "received", "wrong"):
            assert word in labels
    finally:
        menu.Destroy()


def test_the_submenu_is_greyed_out_while_the_master_switch_is_off(frame, monkeypatch):
    """Three live switches under a master that mutes them all would be a lie."""
    monkeypatch.setattr(app.SETTINGS, "sounds_enabled", False)

    menu = app.MainFrame._build_sound_cue_menu(frame)
    try:
        checks = [item for item in menu.GetMenuItems() if item.GetKind() == wx.ITEM_CHECK]
        assert not any(item.IsEnabled() for item in checks)
    finally:
        menu.Destroy()


def test_the_newer_cues_have_files_and_follow_their_switches(monkeypatch):
    folder = app.Path(app.__file__).parent / "EarCons"
    box = Earcons(str(folder))
    started: list[str] = []
    monkeypatch.setattr(box, "_start", lambda path: started.append(app.Path(path).stem))
    for cue in ("needs_you", "queued", "stopped", "tool", "compacted"):
        assert box.play(cue)
    assert started == ["needs-you", "queued", "stopped", "tool", "compacted"]
    box.cues = {"queued": False}
    assert not box.play("queued")
    box.enabled = False
    assert not box.play("stopped")
    # Asked for in Hear and Change Sounds, a sound plays all the same.
    assert box.preview("stopped") and started[-1] == "stopped"


def test_a_burst_of_tools_is_one_tick(monkeypatch):
    box = Earcons(str(app.Path(app.__file__).parent / "EarCons"))
    monkeypatch.setattr(box, "_system", "Nowhere")
    monkeypatch.setattr(box, "_unix_player", lambda: None)
    assert [box.play("tool") for _ in range(3)] == [True, False, False]
