"""Photos as separate files in /config/notes_manager_images/.

Before v4 every photo was a data:image text inside the notes file, so that file
grew with every photo and was rewritten completely on every tick of a checklist.
Now the note only holds a link like /api/notes_manager/images/<name>.jpg.
These functions do file work and run in the executor.
"""
from __future__ import annotations

import base64
import binascii
import os
import re
import uuid

from .const import IMAGE_TYPES, IMAGE_URL

NAME_RE = re.compile(r"^[0-9a-f]{32}\.(jpg|png|gif|webp)$")
DATA_RE = re.compile(r"^data:image/([a-z0-9.+-]+);base64,", re.IGNORECASE)


def file_name(link) -> str | None:
    """The file name when `link` points to one of our photo files."""
    if isinstance(link, str) and link.startswith(IMAGE_URL):
        name = link[len(IMAGE_URL):]
        if NAME_RE.match(name):
            return name
    return None


def is_data_image(value) -> bool:
    return isinstance(value, str) and value.startswith("data:image/")


def to_file(folder: str, value: str) -> str:
    """Save a data:image as a file and return its link.

    Anything we cannot store safely (an unknown or SVG type, broken base64) is
    returned unchanged, so a photo is never lost: it just stays inside the note.
    """
    match = DATA_RE.match(value) if isinstance(value, str) else None
    if not match:
        return value
    ext = IMAGE_TYPES.get(match.group(1).lower())
    if not ext:
        return value
    try:
        raw = base64.b64decode(value[match.end():], validate=True)
    except (binascii.Error, ValueError):
        return value
    if not raw:
        return value
    os.makedirs(folder, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    path = os.path.join(folder, name)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return IMAGE_URL + name


def store_images(folder: str, notes: list) -> None:
    """Turn every data:image in the notes into a file (in place)."""
    for note in notes:
        images = note.get("images") if isinstance(note, dict) else None
        if isinstance(images, list) and any(is_data_image(i) for i in images):
            note["images"] = [to_file(folder, i) for i in images]


def used_files(notes: list) -> set[str]:
    """Names of all photo files that some note links to."""
    names = set()
    for note in notes:
        for link in (note.get("images") or []) if isinstance(note, dict) else []:
            name = file_name(link)
            if name:
                names.add(name)
    return names


def remove_files(folder: str, names: set[str]) -> None:
    for name in names:
        if NAME_RE.match(name):
            try:
                os.remove(os.path.join(folder, name))
            except FileNotFoundError:
                pass
