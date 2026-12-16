"""Programs the frozen Linux build starts must not load the bundle's libraries.

Seen live under WSL with v0.73.0: the system curl picked up the bundled
libcurl through LD_LIBRARY_PATH, failed with "undefined symbol", and Setup's
Install Claude Code reported success with nothing installed.
"""

import pytest

import blind_pilot


@pytest.mark.parametrize(
    "frozen, platform, before, after",
    [
        (True, "linux", {"LD_LIBRARY_PATH": "/bundle"}, {}),
        (
            True,
            "linux",
            {"LD_LIBRARY_PATH": "/bundle:/opt/lib", "LD_LIBRARY_PATH_ORIG": "/opt/lib"},
            {"LD_LIBRARY_PATH": "/opt/lib"},
        ),
        (False, "linux", {"LD_LIBRARY_PATH": "/mine"}, {"LD_LIBRARY_PATH": "/mine"}),
        (True, "darwin", {"LD_LIBRARY_PATH": "/mine"}, {"LD_LIBRARY_PATH": "/mine"}),
    ],
)
def test_children_get_the_library_path_the_user_had(monkeypatch, frozen, platform, before, after):
    for name in ("LD_LIBRARY_PATH", "LD_LIBRARY_PATH_ORIG"):
        monkeypatch.delenv(name, raising=False)
    for name, value in before.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(blind_pilot.sys, "frozen", frozen, raising=False)
    monkeypatch.setattr(blind_pilot.sys, "platform", platform)
    blind_pilot._system_library_path()
    seen = {
        name: blind_pilot.os.environ[name]
        for name in ("LD_LIBRARY_PATH", "LD_LIBRARY_PATH_ORIG")
        if name in blind_pilot.os.environ
    }
    assert seen == after
