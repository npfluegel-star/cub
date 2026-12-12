"""Plain-files mode helpers.

For knowledge-work jobs that operate on a plain folder (no git repo).
Provides snapshot_dir (take a before-snapshot) and plain_diff (compare
current folder state to the snapshot).
"""

import os

# Per-file content cap (lines) and total diff size cap (bytes) for reviewer safety.
_MAX_LINES_PER_FILE = 200
_MAX_TOTAL_BYTES = 400_000

_SKIP_DIRS = {".git", ".cub"}


def _should_skip(name: str) -> bool:
    """Return True if a directory or file should be excluded from traversal."""
    return name.startswith(".") or name in _SKIP_DIRS


def snapshot_dir(folder: str) -> dict:
    """Return a map of relative_path -> (mtime, size) for all non-hidden files.

    - Skips .git, .cub, and any directory/file whose name starts with '.'
    - Paths are relative to `folder`, using forward slashes, sorted for determinism.
    - mtime is a float (seconds since epoch); size is an int (bytes).
    """
    result: dict[str, tuple[float, int]] = {}
    folder = os.path.abspath(folder)
    for dirpath, dirnames, filenames in os.walk(folder):
        # Prune hidden / skipped subdirs in-place (modifies the walk)
        dirnames[:] = sorted(d for d in dirnames if not _should_skip(d))
        for fname in sorted(filenames):
            if _should_skip(fname):
                continue
            full = os.path.join(dirpath, fname)
            rel = os.path.relpath(full, folder).replace(os.sep, "/")
            try:
                st = os.stat(full)
                result[rel] = (st.st_mtime, st.st_size)
            except OSError:
                pass
    return result


def plain_diff(folder: str, snapshot: dict) -> str:
    """Compare current folder state to `snapshot`.

    Returns a human-readable textual diff listing:
    - NEW files (present now, absent in snapshot) with content
    - MODIFIED files (mtime or size changed) with content
    - DELETED files (in snapshot but absent now) — path only

    File content is capped at _MAX_LINES_PER_FILE lines and the total output
    at _MAX_TOTAL_BYTES bytes; truncation is noted inline.
    """
    folder = os.path.abspath(folder)
    current = snapshot_dir(folder)

    # Normalize snapshot values: JSON round-trips tuples as lists; accept both.
    def _norm(v):
        if isinstance(v, (list, tuple)):
            return tuple(v)
        return v

    new_files = sorted(p for p in current if p not in snapshot)
    deleted_files = sorted(p for p in snapshot if p not in current)
    modified_files = sorted(
        p for p in current
        if p in snapshot and _norm(current[p]) != _norm(snapshot[p])
    )

    lines: list[str] = []
    total_bytes = 0

    def _add(text: str) -> bool:
        """Append text to lines; return False if total cap exceeded."""
        nonlocal total_bytes
        b = len(text.encode("utf-8", errors="replace"))
        if total_bytes + b > _MAX_TOTAL_BYTES:
            lines.append("[DIFF TRUNCATED: total size cap reached]")
            return False
        total_bytes += b
        lines.append(text)
        return True

    def _add_file_content(rel: str) -> None:
        full = os.path.join(folder, rel)
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                file_lines = fh.readlines()
        except OSError as exc:
            _add(f"  [could not read file: {exc}]")
            return
        truncated = len(file_lines) > _MAX_LINES_PER_FILE
        shown = file_lines[:_MAX_LINES_PER_FILE]
        content = "".join(shown)
        if not _add(content):
            return
        if truncated:
            _add(f"  ... [{len(file_lines) - _MAX_LINES_PER_FILE} lines truncated]")

    for rel in new_files:
        if not _add(f"NEW: {rel}\n"):
            break
        _add_file_content(rel)
        _add("\n")

    for rel in modified_files:
        if not _add(f"MODIFIED: {rel}\n"):
            break
        _add_file_content(rel)
        _add("\n")

    for rel in deleted_files:
        if not _add(f"DELETED: {rel}\n"):
            break

    return "".join(lines) if lines else "(no changes)"
