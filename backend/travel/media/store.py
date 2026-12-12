"""Where basic photos live on the HDD (photos.md §16.1, D-220).

`/bulk/media/<trip id>/<name>-display.webp` and `-thumb.webp`; `<name>` is the upload's random
id (the row doesn't exist yet when the files are written: files first, then the row, so a row
never points at a missing file). Rows store paths relative to the media root; responses never
carry them. Part files of uploads in progress are under `/bulk/uploads/photos/<owner>/`.
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

from django.conf import settings

log = logging.getLogger(__name__)


def media_root() -> Path:
    return Path(settings.BULK_DIR) / "media"


def trip_dir(trip_id: int) -> Path:
    return media_root() / str(int(trip_id))


def parts_dir(owner_id: int) -> Path:
    return Path(settings.BULK_DIR) / "uploads" / "photos" / str(int(owner_id))


def resolve(relative: str) -> Path | None:
    """The file for a stored relative path, or None if the path could leave the media root."""
    if not relative:
        return None
    root = media_root().resolve()
    path = (root / relative).resolve()
    return path if path.is_relative_to(root) and path != root else None


def _write(path: Path, data: bytes) -> None:
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    temporary.chmod(0o640)
    temporary.rename(path)


def write_photo(trip_id: int, name: str, display: bytes, thumb: bytes) -> tuple[str, str]:
    """Write both renditions; return their relative paths (display, thumb)."""
    folder = trip_dir(trip_id)
    folder.mkdir(parents=True, exist_ok=True)
    paths = (f"{int(trip_id)}/{name}-display.webp", f"{int(trip_id)}/{name}-thumb.webp")
    for relative, data in zip(paths, (display, thumb), strict=True):
        _write(media_root() / relative, data)
    return paths


def adopt(old_relative: str, new_relative: str) -> bool:
    """Give a photo's file its new name in another trip's folder (merging or joining trips,
    D-320): a hard link where the filesystem allows it, else a copy, made under a temporary
    name and renamed into place. The old name goes with its trip's folder once the merge has
    committed; if it rolls back, the new name is an unreferenced file the nightly sweep
    deletes. A file that is already missing stays missing (False; the sweep reports its row)."""
    old, new = resolve(old_relative), resolve(new_relative)
    if old is None or new is None:
        raise ValueError("a photo path outside the media root")
    if old == new:
        return True
    if not old.is_file():
        log.warning("photo file %s is missing; its row moves without it", old_relative)
        return False
    new.parent.mkdir(parents=True, exist_ok=True)
    temporary = new.with_name(new.name + ".tmp")
    temporary.unlink(missing_ok=True)
    try:
        os.link(old, temporary)
    except OSError:
        shutil.copy2(old, temporary)
    temporary.rename(new)
    return True


def delete_files(*relative: str) -> None:
    for item in relative:
        path = resolve(item)
        if path is not None:
            path.unlink(missing_ok=True)


def delete_trip_dir(trip_id: int) -> None:
    folder = trip_dir(trip_id)
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
