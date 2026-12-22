# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for BlindPilot.

One spec for every platform instead of a divergent command line per platform,
so the packaged metadata cannot drift from the workflow that builds it: the
bundle identifier, the version read out of APP_VERSION, the minimum macOS
version, the application icon, and the per-platform hidden imports all live
here. The release workflow builds with:

    python -m PyInstaller --noconfirm --clean BlindPilot.spec

The hooks directory is named in the spec itself (hookspath below).

The spec's own folder (SPECPATH) is where the packaging assets live, so the
build works from any checkout location.
"""

import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

spec_dir = Path(SPECPATH)  # noqa: F821  (PyInstaller global)

app_version_match = re.search(
    r'^APP_VERSION = "([^"]+)"$',
    (spec_dir / "blindpilot_app.py").read_text(encoding="utf-8"),
    re.MULTILINE,
)
if app_version_match is None:
    raise SystemExit("could not read APP_VERSION out of blindpilot_app.py")
APP_VERSION = app_version_match.group(1)

datas = [
    ("EarCons", "EarCons"),
    ("museai_cli_patch/sitecustomize.py", "museai_cli_patch"),
    # The window icon. The app looks for it under sys._MEIPASS/packaging when
    # frozen, so it ships beside the sounds rather than only inside the EXE.
    ("packaging/BlindPilot.ico", "packaging"),
]
# Prism's license texts (MPL-2.0 and its bundled libraries), copied beside
# the library by tools/prism/build-*. One datas entry, every platform.
if (spec_dir / "packaging" / "prism-licenses").is_dir():
    datas.append(("packaging/prism-licenses", "prism-licenses"))
# Imported only when a response is opened as a formatted page.
hiddenimports = ["wx.html2"]
binaries = []

# websocket's jsonrpc/transport submodules are imported by name at runtime, and
# a hidden import of the package alone leaves them out — the remote Hermes
# backend then reports the package as missing on a machine that has it. Measured
# on a packaged build, not assumed.
_websocket_datas, _websocket_binaries, _websocket_hidden = collect_all("websocket")
datas += _websocket_datas
binaries += _websocket_binaries
hiddenimports += _websocket_hidden

if sys.platform == "win32":
    # FreeBuff pseudoconsole is created directly via ctypes; no terminal package ships.
    # accessible_output2 loads its outputs by iterating the package at
    # runtime.
    hiddenimports += ["accessible_output2", "accessible_output2.outputs"]
    # Computer use imports pywinauto lazily, so static analysis never sees it;
    # without this the frozen build reports the package as missing.
    _pywinauto_datas, _pywinauto_binaries, _pywinauto_hidden = collect_all("pywinauto")
    datas += _pywinauto_datas
    binaries += _pywinauto_binaries
    hiddenimports += _pywinauto_hidden
    # The 32-bit SAPI helper (tools/sapi32/build.ps1 builds it into
    # packaging/ before PyInstaller runs). Optional so a source build
    # without MSVC still packages; without it the 32-bit voices simply do
    # not appear in the speech picker.
    _sapi32_helper = spec_dir / "packaging" / "BlindPilotSapi32.exe"
    if _sapi32_helper.is_file():
        binaries.append((str(_sapi32_helper), "."))
    _prism_lib = spec_dir / "packaging" / "prism.dll"
    if _prism_lib.is_file():
        binaries.append((str(_prism_lib), "."))
    app_icon = str(spec_dir / "packaging" / "BlindPilot.ico")

    # Explorer's Properties tab and the SmartScreen prompt read the version
    # resource. Without one both show a nameless program with no version.
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo,
        StringFileInfo,
        StringStruct,
        StringTable,
        VarFileInfo,
        VarStruct,
        VSVersionInfo,
    )

    # A Windows file version is four numbers. Take what APP_VERSION has and
    # pad with zeros, so a pre-release tag does not break the build.
    _version_numbers = [int(part) for part in re.findall(r"\d+", APP_VERSION)][:4]
    _version_numbers += [0] * (4 - len(_version_numbers))
    _version_tuple = tuple(_version_numbers)
    version_info = VSVersionInfo(
        ffi=FixedFileInfo(
            filevers=_version_tuple,
            prodvers=_version_tuple,
            mask=0x3F,
            flags=0x0,
            OS=0x40004,
            fileType=0x1,
            subtype=0x0,
            date=(0, 0),
        ),
        kids=[
            StringFileInfo(
                [
                    StringTable(
                        "040904B0",
                        [
                            StringStruct("CompanyName", "serrebidev"),
                            StringStruct("FileDescription", "BlindPilot"),
                            StringStruct("FileVersion", APP_VERSION),
                            StringStruct("InternalName", "BlindPilot"),
                            StringStruct(
                                "LegalCopyright",
                                "Copyright (c) 2026 doubletaponair and BlindPilot contributors",
                            ),
                            StringStruct("OriginalFilename", "BlindPilot.exe"),
                            StringStruct("ProductName", "BlindPilot"),
                            StringStruct("ProductVersion", APP_VERSION),
                        ],
                    )
                ]
            ),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )

    # PyInstaller's stock manifest says nothing about DPI, so Windows would
    # draw the frozen app at 96 DPI and stretch the bitmap on a high DPI
    # display. This one declares per-monitor awareness, which wxWidgets
    # 3.3 handles, with the older system-DPI flag as the fallback.
    manifest = str(spec_dir / "packaging" / "BlindPilot.manifest")
else:
    # pexpect drives the pseudo-terminal on macOS and Linux only; it is not
    # installed on Windows, where naming it made PyInstaller warn every build.
    hiddenimports += ["pexpect"]
    app_icon = None
    version_info = None
    manifest = None

if sys.platform == "darwin":
    # Voice input and global shortcuts import these inside functions.
    hiddenimports += ["Speech", "AVFoundation", "Foundation", "AppKit"]
    _prism_lib = spec_dir / "packaging" / "libprism.dylib"
    if _prism_lib.is_file():
        binaries.append((str(_prism_lib), "."))
elif sys.platform.startswith("linux"):
    # Voice input's speech engine ships native libraries beside its module,
    # and the desktop portals talk D-Bus through jeepney; both load lazily.
    for _package in ("sherpa_onnx", "jeepney"):
        _datas, _binaries, _hidden = collect_all(_package)
        datas += _datas
        binaries += _binaries
        hiddenimports += _hidden
    hiddenimports += ["portal", "numpy"]
    _prism_lib = spec_dir / "packaging" / "libprism.so"
    if _prism_lib.is_file():
        binaries.append((str(_prism_lib), "."))

# An arm64 bundle: Apple Silicon only (Brandon's call, 2026-11-07 — the
# universal2 build cannot collect wcwidth's single-arch C extension, which
# pyte pulls in, and Intel Macs are not a primary platform).
target_arch = "arm64" if sys.platform == "darwin" else None

a = Analysis(
    [str(spec_dir / "blind_pilot.py")],
    pathex=[str(spec_dir)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    # The hooks directory travels inside the spec: PyInstaller refuses the
    # --additional-hooks-dir CLI flag once a .spec file is given, and the
    # workflow builds from the spec.
    hookspath=[str(spec_dir / "hooks")],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BlindPilot",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon=app_icon,
    version=version_info,
    manifest=manifest,
    target_arch=target_arch,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    name="BlindPilot",
)

if sys.platform == "darwin":
    # The version and the rest of the bundle metadata come from here, not from
    # PyInstaller defaults, so Finder's Get Info shows a finished product.
    app = BUNDLE(
        coll,
        name="BlindPilot.app",
        icon=str(spec_dir / "packaging" / "BlindPilot.icns"),
        bundle_identifier="com.serrebidev.blindpilot",
        info_plist={
            "CFBundleName": "BlindPilot",
            "CFBundleDisplayName": "BlindPilot",
            "CFBundleShortVersionString": APP_VERSION,
            "CFBundleVersion": APP_VERSION,
            "CFBundleHelpBookName": "BlindPilot",
            "CFBundleSignature": "????",
            # Apple silicon cannot run below 11.0, and the arm64 wxPython
            # wheel this builds against is macOS 11+.
            "LSMinimumSystemVersion": "11.0",
            "LSApplicationCategoryType": "public.app-category.developer-tools",
            "NSHighResolutionCapable": True,
            "NSSupportsAutomaticGraphicsSwitching": True,
            "NSPrincipalClass": "NSApplication",
            # Voice input. macOS refuses the microphone and speech recognition
            # to an app that does not say why it wants them.
            "NSMicrophoneUsageDescription": (
                "BlindPilot listens only while you have turned on voice input."
            ),
            "NSSpeechRecognitionUsageDescription": (
                "BlindPilot turns what you say into messages, on this Mac."
            ),
            "NSHumanReadableCopyright": (
                "Copyright (c) 2026 doubletaponair and BlindPilot contributors"
            ),
        },
    )
