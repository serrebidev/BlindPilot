"""The file edits an agent reports while it works, for a folder git does not watch.

Claude Code and Codex send each edit with its diff. Only those are known here:
what a shell command changed is not.
"""

from __future__ import annotations

import os
from typing import NamedTuple, Sequence

from localization import tr

# How many files the line after a turn names.
_NAMED = 5


class Edit(NamedTuple):
    path: str
    kind: str  # "add", "delete" or "update", as Codex names them
    diff: str  # unified diff hunks, without file headers


class EditedFile(NamedTuple):
    path: str
    label: str
    diff: str


def _whole(text: object, sign: str) -> str:
    """A file's whole text as one hunk of added or removed lines."""
    lines = str(text or "").splitlines()
    return "\n".join([f"@@ -1 +1,{len(lines)} @@", *(sign + line for line in lines)])


def from_claude(result: object) -> list[Edit]:
    """The edit in the `tool_use_result` of Claude Code's Edit or Write, if it is one."""
    if not isinstance(result, dict) or not isinstance(result.get("structuredPatch"), list):
        return []
    path = result.get("filePath")
    if not isinstance(path, str) or not path:
        return []
    if result.get("type") == "create":
        return [Edit(path, "add", _whole(result.get("content"), "+"))]
    diff = []
    for hunk in result["structuredPatch"]:
        if isinstance(hunk, dict) and isinstance(hunk.get("lines"), list):
            diff.append(f"@@ -{hunk.get('oldStart') or 0} +{hunk.get('newStart') or 0} @@")
            diff += map(str, hunk["lines"])
    return [Edit(path, "update", "\n".join(diff))] if diff else []


def from_codex(item: dict) -> list[Edit]:
    """The edits in a finished Codex `fileChange` item."""
    if item.get("type") != "fileChange" or item.get("status") in ("failed", "declined"):
        return []
    edits = []
    changes = item.get("changes")
    for change in changes if isinstance(changes, list) else []:
        if not isinstance(change, dict) or not change.get("path"):
            continue
        kind = change.get("kind")
        moved = kind.get("move_path") if isinstance(kind, dict) else None
        word = str((kind.get("type") if isinstance(kind, dict) else kind) or "update")
        diff = str(change.get("diff") or "")
        if word == "update":
            # Codex adds the new name of a moved file after its diff.
            diff = diff.removesuffix(f"\n\nMoved to: {moved}")
            diff = diff[max(diff.find("@@"), 0) :]
        else:
            diff = _whole(diff, "+" if word == "add" else "-")
        edits.append(Edit(str(moved or change["path"]), word, diff))
    return edits


def _counts(diff: str) -> str:
    lines = diff.splitlines()
    added = sum(line.startswith("+") for line in lines)
    removed = sum(line.startswith("-") for line in lines)
    if not added:
        if not removed:
            return ""
        return tr("1 line removed") if removed == 1 else tr("{count} lines removed", count=removed)
    if not removed:
        return tr("1 line added") if added == 1 else tr("{count} lines added", count=added)
    if added == 1:
        return tr("1 line added, {removed} removed", removed=removed)
    return tr("{count} lines added, {removed} removed", count=added, removed=removed)


def by_file(edits: Sequence[Edit], cwd: str) -> list[EditedFile]:
    """One entry per file, in the order first edited; one made and deleted again is left out."""
    grouped: dict[str, list[Edit]] = {}
    for edit in edits:
        path = os.path.normpath(os.path.join(cwd, edit.path))
        grouped.setdefault(os.path.normcase(path), []).append(edit._replace(path=path))
    files = []
    for group in grouped.values():
        path, diff = group[0].path, "\n".join(edit.diff for edit in group)
        what = _counts(diff)
        if group[-1].kind == "delete":
            if group[0].kind == "add":
                continue
            what = tr("deleted")
        elif group[0].kind == "add":
            what = ", ".join(filter(None, (tr("new file"), what)))
        files.append(
            EditedFile(path, ", ".join(filter(None, (os.path.basename(path), what))), diff)
        )
    return files


def summary(edits: Sequence[Edit], cwd: str) -> str:
    """ "Changed 2 files: greet.py, 2 lines added, 1 removed; notes.txt, deleted", or nothing."""
    files = by_file(edits, cwd)
    if not files:
        return ""
    named = [file.label for file in files[:_NAMED]]
    more = len(files) - _NAMED
    if more > 0:
        named.append(tr("and 1 more") if more == 1 else tr("and {count} more", count=more))
    said = "; ".join(named)
    if len(files) == 1:
        return tr("Changed 1 file: {files}", files=said)
    return tr("Changed {count} files: {files}", count=len(files), files=said)


def list_label(file: EditedFile, cwd: str) -> str:
    """The file's row in Changed Files, which also says where it is."""
    folder = os.path.dirname(file.path)
    inside = os.path.normcase(folder + os.sep).startswith(os.path.normcase(os.path.join(cwd, "")))
    where = os.path.relpath(folder, cwd) if inside else folder
    if where == os.curdir:
        return file.label
    return tr("{file}, in {folder}", file=file.label, folder=where)
