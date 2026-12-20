"""A copy from the Microsoft Store leaves to Windows what Windows does not let it do."""

import os

import agent_backends
import store_copy


def test_a_source_run_is_not_a_store_copy():
    assert store_copy.store_app_id() == ""


def test_codex_starts_a_store_copy_through_its_alias(monkeypatch):
    monkeypatch.setattr(store_copy, "store_app_id", lambda: "SerrebiDev.BlindPilot_x!App")
    monkeypatch.setenv("LOCALAPPDATA", os.path.join("C:", "Local"))

    command = agent_backends.plan_token_command(7)

    expected = os.path.join("C:", "Local", "Microsoft", "WindowsApps", store_copy.ALIAS)
    assert command[0] == expected
    assert command[-1] == "7"


def test_only_a_store_copy_has_its_folder_created_by_another_program(monkeypatch, tmp_path):
    commands = []
    monkeypatch.setattr(
        store_copy.subprocess, "run", lambda command, **_options: commands.append(command)
    )
    monkeypatch.setattr(store_copy.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    folder = tmp_path / "BlindPilot"

    store_copy.share_data_folder(folder)
    assert commands == []

    monkeypatch.setattr(store_copy, "store_app_id", lambda: "SerrebiDev.BlindPilot_x!App")
    store_copy.share_data_folder(folder)
    assert commands == [f'cmd /d /c mkdir "{folder}"']

    folder.mkdir()
    store_copy.share_data_folder(folder)
    assert len(commands) == 1
