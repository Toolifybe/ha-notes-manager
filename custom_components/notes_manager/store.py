"""The notes file: safe loading and saving, photos as files, the one-time backup."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import uuid
from datetime import datetime

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import BACKUP_DIR, DOMAIN, EVENT_UPDATED, IMAGES_DIR, NOTE_FIELDS, NOTES_FILE, QUIET_FIELDS
from .images import is_data_image, remove_files, store_images, used_files
from .reminders import Reminders

_LOGGER = logging.getLogger(__name__)


class DataFileError(Exception):
    """The notes file exists but cannot be read. Never overwrite it."""


def _read(path: str):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("notes"), list):
        raise ValueError("unexpected content")
    return data


def load_notes_file(path: str) -> dict:
    """Load the notes.

    A missing file means no notes yet. A broken file is NOT treated as empty
    (that used to wipe all notes on the next save): it is copied aside, the
    last good backup (.bak) is used, and otherwise an error is raised so
    nothing gets overwritten.
    """
    if not os.path.exists(path):
        return {"notes": []}
    try:
        return _read(path)
    except (ValueError, OSError) as err:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            shutil.copy2(path, f"{path}.corrupt-{stamp}")
        except OSError:
            pass
        try:
            data = _read(path + ".bak")
            _LOGGER.warning("Notes Manager: %s was damaged (%s), backup used", path, err)
            return data
        except (ValueError, OSError):
            pass
        _LOGGER.error("Notes Manager: %s cannot be read (%s); nothing will be overwritten", path, err)
        raise DataFileError("notes file is damaged") from err


def save_notes_file(path: str, data: dict) -> None:
    """Write atomically: temp file first, keep the previous version as .bak."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    if os.path.exists(path):
        try:
            shutil.copy2(path, path + ".bak")
        except OSError:
            pass
    os.replace(tmp, path)


def backup_once(hass: HomeAssistant) -> str | None:
    """Copy the notes file to /config/notes_manager_backup_v3/ the first time v4 starts.

    An existing backup folder is never touched, so the copy always holds the notes
    exactly as they were before the update (photos included, as they were stored
    inside the file then). Returns the folder when a backup was made.
    """
    target = hass.config.path(BACKUP_DIR)
    if os.path.exists(target):
        return None
    files = [hass.config.path(NOTES_FILE + ext) for ext in ("", ".bak")]
    files = [f for f in files if os.path.isfile(f)]
    if not files:
        return None
    tmp = target + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for f in files:
        shutil.copy2(f, tmp)
    os.replace(tmp, target)
    return target


def is_quiet_change(note: dict, body: dict) -> bool:
    """True when only the pin or ticks of a checklist change."""
    for field in NOTE_FIELDS:
        if field not in body or field in QUIET_FIELDS:
            continue
        if field == "checklist":
            old = [str(i.get("text", "")) for i in note.get("checklist") or [] if isinstance(i, dict)]
            new = [str(i.get("text", "")) for i in body.get("checklist") or [] if isinstance(i, dict)]
            if old != new:
                return False
        elif body[field] != note.get(field):
            return False
    return True


def build_note(body: dict, existing: dict | None = None) -> dict:
    """A new note from `body`, or `existing` changed in place."""
    now = dt_util.now().isoformat()
    if existing:
        quiet = is_quiet_change(existing, body)
        if "reminder" in body and body["reminder"] != existing.get("reminder"):
            existing.pop("reminded_at", None)  # new time: remind again
        for field in NOTE_FIELDS:
            if field in body:
                existing[field] = body[field]
        if not quiet:
            existing["updated_at"] = now
        return existing
    return {
        "id": str(uuid.uuid4()),
        "title": body.get("title", "Untitled"),
        "content": body.get("content", ""),
        "color": body.get("color", "yellow"),
        "type": body.get("type", "text"),
        "checklist": body.get("checklist", []),
        "images": body.get("images", []),
        "pinned": body.get("pinned", False),
        "reminder": body.get("reminder", None),
        "category": body.get("category", ""),
        "priority": body.get("priority", ""),
        "created_at": now,
        "updated_at": now,
    }


def find(data: dict, note_id: str) -> dict | None:
    return next((n for n in data["notes"] if n.get("id") == note_id), None)


class NotesStore:
    """All reads/writes go through here: off the event loop, one at a time."""

    def __init__(self, hass: HomeAssistant):
        self.hass = hass
        self.path = hass.config.path(NOTES_FILE)
        self.images = hass.config.path(IMAGES_DIR)
        self.lock = asyncio.Lock()
        self.reminders = Reminders(self)

    async def load(self) -> dict:
        return await self.hass.async_add_executor_job(load_notes_file, self.path)

    def _update(self, fn):
        """Load, let fn change the data, store new photos as files, save, then
        delete photo files that no note uses any more. Runs in the executor."""
        data = load_notes_file(self.path)
        before = used_files(data["notes"])
        result = fn(data)
        store_images(self.images, data["notes"])
        save_notes_file(self.path, data)
        remove_files(self.images, before - used_files(data["notes"]))
        return data, result

    async def update(self, fn):
        """Change the notes with fn(data); returns fn's result."""
        async with self.lock:
            data, result = await self.hass.async_add_executor_job(self._update, fn)
        await self.reminders.schedule(data)
        return result

    async def move_photos_to_files(self) -> int:
        """Once: photos stored inside the notes file (before v4) become files."""
        data = await self.load()
        count = sum(1 for n in data["notes"] for i in (n.get("images") or []) if is_data_image(i))
        if count:
            await self.update(lambda _data: None)
            _LOGGER.info("Notes Manager: %s photos moved to /config/%s", count, IMAGES_DIR)
        return count

    def fire(self, action: str, note: dict | None = None, *, note_id: str | None = None,
             images_changed: bool = False):
        """Tell open cards what changed.

        Photo links are short now, so they are sent along. A photo that is still a
        data:image (one that could not become a file) is not: Home Assistant stores
        every event in its database. Cards then fetch the note itself.
        """
        payload: dict = {"action": action}
        if note is not None:
            light = dict(note)
            images = note.get("images") or []
            if any(is_data_image(i) for i in images):
                light.pop("images", None)
            light["image_count"] = len(images)
            payload["note"] = light
            payload["images_changed"] = images_changed
        if note_id is not None:
            payload["note_id"] = note_id
        self.hass.bus.async_fire(EVENT_UPDATED, payload)


def loaded_store(hass: HomeAssistant) -> NotesStore | None:
    """The store of the loaded config entry, or None while the integration is not loaded."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data
    return None
