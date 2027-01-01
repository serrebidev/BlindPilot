"""Import sound packs: folders of files named after cue sounds.

A pack is a zip holding files named after the cues (``send``,
``received``, ``in_progress``, ``error`` and `earcons.MORE_CUES`; any
supported audio extension),
optionally inside one folder. Importing extracts to ``<packs_dir>/<name>/``
atomically and reports cue names it does not know instead of installing
them. Traversal, links and oversize entries are rejected.
"""

from __future__ import annotations

import shutil
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from earcons import MORE_CUES, cue_suffixes
from localization import tr

CUE_NAMES = ("send", "received", "in_progress", "error", *MORE_CUES)
_MAX_PACK_BYTES = 64 * 1024 * 1024


@dataclass
class ImportPackResult:
    folder: Path
    unknown: tuple[str, ...] = ()


def _cue_name(filename: str) -> str:
    stem = Path(filename).stem.lower()
    for cue in CUE_NAMES:
        if stem in (cue, cue.replace("_", "-"), cue.replace("_", "_")):
            return cue
    return ""


def import_sound_pack(zip_path: Path, packs_dir: Path) -> ImportPackResult:
    """Install a sound pack zip. Raises ValueError with a spoken reason."""
    zip_path = Path(zip_path)
    if not zipfile.is_zipfile(zip_path):
        raise ValueError(tr("This file is not a sound-pack zip."))
    packs_dir = Path(packs_dir)
    packs_dir.mkdir(parents=True, exist_ok=True)
    name = zip_path.stem or "pack"
    safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in name).strip() or "pack"
    destination = packs_dir / safe
    if destination.is_dir() and any(destination.iterdir()):
        raise ValueError(tr("A sound pack named {safe!r} already exists.", safe=safe))
    with tempfile.TemporaryDirectory(prefix="blindpilot-pack-") as tmp:
        staged = Path(tmp) / "pack"
        staged.mkdir()
        unknown = []
        total = 0
        with zipfile.ZipFile(zip_path) as bundle:
            for info in bundle.infolist():
                raw = info.filename.replace("\\", "/")
                parts = [p for p in raw.split("/") if p not in ("", ".")]
                if not parts or any(p == ".." for p in parts):
                    raise ValueError(
                        tr("Pack entry {filename!r} is not a safe name.", filename=info.filename)
                    )
                if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    raise ValueError(
                        tr("Pack entry {filename!r} is a link.", filename=info.filename)
                    )
                if info.is_dir():
                    continue
                total += info.file_size
                if total > _MAX_PACK_BYTES:
                    raise ValueError(tr("The pack is too large."))
                try:
                    data = bundle.read(info)
                except RuntimeError as exc:  # a password, or a compression zipfile lacks
                    raise ValueError(
                        tr("This pack has a password or an unsupported compression.")
                    ) from exc
                except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
                    raise ValueError(tr("This pack is damaged.")) from exc
                target_name = parts[-1]
                cue = _cue_name(target_name)
                if not cue or Path(target_name).suffix.lower() not in cue_suffixes():
                    unknown.append(target_name)
                    continue
                staged.joinpath(f"{cue}{Path(target_name).suffix.lower()}").write_bytes(data)
        if not any(staged.iterdir()):
            kinds = ", ".join(suffix[1:].upper() for suffix in cue_suffixes())
            raise ValueError(
                tr("The pack has no recognizable cue sounds of these kinds: {kinds}.", kinds=kinds)
            )
        if destination.is_dir():
            shutil.rmtree(destination)
        # The temp folder may be on another filesystem (tmpfs /tmp on Linux),
        # where a rename fails with EXDEV; move falls back to copying.
        shutil.move(str(staged), str(destination))
    return ImportPackResult(folder=destination, unknown=tuple(sorted(set(unknown))))
