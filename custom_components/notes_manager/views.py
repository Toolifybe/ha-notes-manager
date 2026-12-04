"""HTTP API used by the card (/api/notes_manager/...).

The views are registered once per Home Assistant start (they cannot be removed)
and look up the loaded config entry on every request: 503 while it is not loaded.
"""
from __future__ import annotations

import os

import voluptuous as vol
from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.util import dt as dt_util

from .const import COLORS, CONTENT_TYPES, IMAGE_URL, MAX_IMAGE_LEN, MAX_IMAGES, MAX_TEXT_LEN, PRIORITIES, TYPES
from .images import NAME_RE
from .store import DataFileError, NotesStore, build_note, find, loaded_store


def is_image(value) -> bool:
    """Uploaded photo (data:image), web link or local path (the same rule as the card)."""
    return (isinstance(value, str) and len(value) <= MAX_IMAGE_LEN
            and value.startswith(("data:image/", "http://", "https://", "/")) and not value.startswith("//"))


def _images(value):
    """Keep the valid images; others are dropped (the card never shows them either)."""
    if not isinstance(value, list):
        raise vol.Invalid("images must be a list")
    keep = [v for v in value if is_image(v)]
    if len(keep) > MAX_IMAGES:
        raise vol.Invalid(f"at most {MAX_IMAGES} images per note")
    return keep


def _iso_or_none(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str) or dt_util.parse_datetime(value) is None:
        raise vol.Invalid("reminder must be a date and time (ISO 8601)")
    return value


_text = vol.All(str, vol.Length(max=MAX_TEXT_LEN))

# What the card may send to the API. Unknown fields (id, created_at, ...) are dropped.
NOTE_BODY_SCHEMA = vol.Schema(
    {
        vol.Optional("title"): vol.All(str, vol.Length(max=1000)),
        vol.Optional("content"): _text,
        vol.Optional("color"): vol.In(COLORS),
        vol.Optional("type"): vol.In(TYPES),
        vol.Optional("checklist"): vol.All(list, vol.Length(max=1000), [vol.Schema(
            {vol.Optional("text", default=""): _text, vol.Optional("checked", default=False): bool},
            extra=vol.REMOVE_EXTRA)]),
        vol.Optional("images"): _images,
        vol.Optional("pinned"): bool,
        vol.Optional("reminder"): _iso_or_none,
        vol.Optional("category"): vol.All(str, vol.Length(max=200)),
        vol.Optional("priority"): vol.In(PRIORITIES),
    },
    extra=vol.REMOVE_EXTRA,
)


def _store(request) -> NotesStore:
    store = loaded_store(request.app["hass"])
    if store is None:
        raise web.HTTPServiceUnavailable(text='{"error": "Notes Manager is not loaded"}',
                                         content_type="application/json")
    return store


def _error(view, err):
    return view.json({"error": str(err)}, status_code=500)


async def _valid_body(view, request):
    """(body, None) when the request is valid, else (None, 400 response)."""
    try:
        body = await request.json()
    except ValueError:
        return None, view.json_message("Invalid JSON", status_code=400)
    if not isinstance(body, dict):
        return None, view.json_message("A note must be an object", status_code=400)
    try:
        return NOTE_BODY_SCHEMA(body), None
    except vol.Invalid as err:
        return None, view.json_message(f"Invalid note: {err}", status_code=400)


class NotesView(HomeAssistantView):
    url = "/api/notes_manager/notes"
    name = "api:notes_manager:notes"
    requires_auth = True

    async def get(self, request):
        store = _store(request)
        try:
            data = await store.load()
        except DataFileError as err:
            return _error(self, err)
        return self.json(data["notes"])

    async def post(self, request):
        store = _store(request)
        body, error = await _valid_body(self, request)
        if error is not None:
            return error
        note = build_note(body)
        try:
            await store.update(lambda data: data["notes"].append(note))
        except (DataFileError, OSError) as err:
            return _error(self, err)
        store.fire("add", note, images_changed=bool(note.get("images")))
        return self.json(note)


class NoteDetailView(HomeAssistantView):
    url = "/api/notes_manager/notes/{note_id}"
    name = "api:notes_manager:note_detail"
    requires_auth = True

    async def get(self, request, note_id):
        """One note (cards use this after a live update)."""
        store = _store(request)
        try:
            data = await store.load()
        except DataFileError as err:
            return _error(self, err)
        note = find(data, note_id)
        if note is None:
            return self.json_message("Note not found", status_code=404)
        return self.json(note)

    async def put(self, request, note_id):
        store = _store(request)
        body, error = await _valid_body(self, request)
        if error is not None:
            return error

        def change(data):
            note = find(data, note_id)
            if note is None:
                return None
            before = list(note.get("images") or [])
            build_note(body, existing=note)
            return note, before != list(note.get("images") or [])

        try:
            result = await store.update(change)
        except (DataFileError, OSError) as err:
            return _error(self, err)
        if result is None:
            return self.json_message("Note not found", status_code=404)
        note, images_changed = result
        store.fire("update", note, images_changed=images_changed)
        return self.json(note)

    async def delete(self, request, note_id):
        store = _store(request)

        def change(data):
            before = len(data["notes"])
            data["notes"] = [n for n in data["notes"] if n.get("id") != note_id]
            return len(data["notes"]) < before

        try:
            deleted = await store.update(change)
        except (DataFileError, OSError) as err:
            return _error(self, err)
        if not deleted:
            return self.json_message("Note not found", status_code=404)
        store.fire("delete", note_id=note_id)
        return self.json_message("Note deleted")


class ImageView(HomeAssistantView):
    """A photo of a note. Only for logged-in users: the card fetches it with the
    login token (fetchWithAuth), so the photos are never public."""

    url = IMAGE_URL + "{name}"
    name = "api:notes_manager:image"
    requires_auth = True

    async def get(self, request, name):
        store = _store(request)
        if not NAME_RE.match(name):
            return self.json_message("Not found", status_code=404)
        path = os.path.join(store.images, name)
        if not await request.app["hass"].async_add_executor_job(os.path.isfile, path):
            return self.json_message("Not found", status_code=404)
        return web.FileResponse(path, headers={
            "Content-Type": CONTENT_TYPES[name.rsplit(".", 1)[1]],
            # a file never changes: a new photo gets a new name
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        })


ALL_VIEWS = (NotesView, NoteDetailView, ImageView)
