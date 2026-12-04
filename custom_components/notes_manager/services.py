"""Actions of the Notes Manager (registered once, they use the loaded config entry)."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import COLORS, DOMAIN, PRIORITIES, TYPES
from .store import DataFileError, NotesStore, build_note, find, loaded_store

EXTRA_FIELDS = {
    vol.Optional("type"): vol.In(TYPES),
    vol.Optional("items"): vol.All(cv.ensure_list, [cv.string]),
    vol.Optional("category"): cv.string,
    vol.Optional("priority"): vol.In(PRIORITIES),
    vol.Optional("pinned"): cv.boolean,
    vol.Optional("reminder"): vol.Any(None, cv.datetime),
}

ADD_NOTE_SCHEMA = vol.Schema({
    vol.Required("title"): cv.string,
    vol.Optional("content", default=""): cv.string,
    vol.Optional("color", default="yellow"): vol.In(COLORS),
    **EXTRA_FIELDS,
})

UPDATE_NOTE_SCHEMA = vol.Schema({
    vol.Required("note_id"): cv.string,
    vol.Optional("title"): cv.string,
    vol.Optional("content"): cv.string,
    vol.Optional("color"): vol.In(COLORS),
    **EXTRA_FIELDS,
})

DELETE_NOTE_SCHEMA = vol.Schema({vol.Required("note_id"): cv.string})


def service_body(data: dict) -> dict:
    """Service data → note fields ("items" becomes the checklist)."""
    body = {k: v for k, v in data.items() if k not in ("items", "reminder", "note_id")}
    if "items" in data:
        body["checklist"] = [{"text": t, "checked": False} for t in data["items"] if str(t).strip()]
        body.setdefault("type", "checklist")
    if "reminder" in data:
        when = data["reminder"]
        if when is not None and when.tzinfo is None:
            when = when.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
        body["reminder"] = dt_util.as_utc(when).isoformat() if when else None
    return body


def _store(hass: HomeAssistant) -> NotesStore:
    store = loaded_store(hass)
    if store is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return store


def _damaged() -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key="file_damaged")


def _not_found(note_id: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key="note_not_found",
                                  translation_placeholders={"note_id": note_id})


def async_setup_services(hass: HomeAssistant) -> None:
    async def handle_add_note(call: ServiceCall) -> None:
        store = _store(hass)
        if not str(call.data.get("title", "")).strip():
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="empty_title")
        note = build_note(service_body(dict(call.data)))
        try:
            await store.update(lambda data: data["notes"].append(note))
        except DataFileError as err:
            raise _damaged() from err
        store.fire("add", note)

    async def handle_update_note(call: ServiceCall) -> None:
        store = _store(hass)
        note_id = call.data["note_id"]

        def change(data):
            note = find(data, note_id)
            return None if note is None else build_note(service_body(dict(call.data)), existing=note)

        try:
            note = await store.update(change)
        except DataFileError as err:
            raise _damaged() from err
        if note is None:
            raise _not_found(note_id)
        store.fire("update", note)  # actions cannot change photos

    async def handle_delete_note(call: ServiceCall) -> None:
        store = _store(hass)
        note_id = call.data["note_id"]

        def change(data):
            before = len(data["notes"])
            data["notes"] = [n for n in data["notes"] if n.get("id") != note_id]
            return len(data["notes"]) < before

        try:
            deleted = await store.update(change)
        except DataFileError as err:
            raise _damaged() from err
        if not deleted:
            raise _not_found(note_id)
        store.fire("delete", note_id=note_id)

    hass.services.async_register(DOMAIN, "add_note", handle_add_note, schema=ADD_NOTE_SCHEMA)
    hass.services.async_register(DOMAIN, "update_note", handle_update_note, schema=UPDATE_NOTE_SCHEMA)
    hass.services.async_register(DOMAIN, "delete_note", handle_delete_note, schema=DELETE_NOTE_SCHEMA)
