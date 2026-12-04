"""HTTP API and actions: validation, events and errors."""
import json
from datetime import timedelta
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import async_capture_events, async_fire_time_changed

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.notes_manager.const import DOMAIN, IMAGE_URL

from .conftest import PHOTO, read_notes, write_notes


async def test_api_validation(hass: HomeAssistant, loaded, hass_client, config_dir: Path) -> None:
    client = await hass_client()
    for bad in ({"title": "x", "color": "zwart"}, {"title": ["lijst"]}, {"title": "x", "priority": "urgent"},
                {"title": "x", "images": [PHOTO] * 21}, {"title": "x", "reminder": "morgen"}, ["geen", "object"]):
        resp = await client.post("/api/notes_manager/notes", json=bad)
        assert resp.status == 400, bad
    note = await (await client.post("/api/notes_manager/notes", json={
        "title": "ok", "id": "hack", "created_at": "x", "images": ["javascript:alert(1)", "//evil", "/local/a.png"],
        "reminder": "2030-01-01T10:00:00+01:00", "priority": "high", "color": "blue"})).json()
    assert note["id"] != "hack"
    assert note["images"] == ["/local/a.png"]
    assert [n["title"] for n in read_notes(config_dir)] == ["ok"]


async def test_quiet_changes_and_images_changed(hass: HomeAssistant, loaded, hass_client) -> None:
    events = async_capture_events(hass, "notes_manager_updated")
    client = await hass_client()
    note = await (await client.post("/api/notes_manager/notes", json={
        "title": "Foto", "images": [PHOTO], "type": "checklist", "checklist": [{"text": "a", "checked": False}]})).json()
    resp = await client.put(f"/api/notes_manager/notes/{note['id']}", json={"checklist": [{"text": "a", "checked": True}]})
    got = await resp.json()
    assert got["updated_at"] == note["updated_at"]  # ticking is not editing
    await hass.async_block_till_done()
    assert events[-1].data["images_changed"] is False

    await client.put(f"/api/notes_manager/notes/{note['id']}", json={**note, "title": "Foto 2"})
    await hass.async_block_till_done()
    assert events[-1].data["images_changed"] is False

    await client.put(f"/api/notes_manager/notes/{note['id']}", json={"images": []})
    await hass.async_block_till_done()
    assert events[-1].data["images_changed"] is True

    got = await (await client.get(f"/api/notes_manager/notes/{note['id']}")).json()
    assert got["title"] == "Foto 2" and got["images"] == []
    assert (await client.get("/api/notes_manager/notes/onbekend")).status == 404
    assert (await client.put("/api/notes_manager/notes/onbekend", json={"title": "x"})).status == 404
    assert (await client.delete("/api/notes_manager/notes/onbekend")).status == 404


async def test_service_errors(hass: HomeAssistant, loaded) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "update_note", {"note_id": "nee", "title": "x"}, blocking=True)
    assert err.value.translation_key == "note_not_found" and err.value.translation_placeholders == {"note_id": "nee"}
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "delete_note", {"note_id": "nee"}, blocking=True)
    assert err.value.translation_key == "note_not_found"
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "add_note", {"title": "  "}, blocking=True)
    assert err.value.translation_key == "empty_title"


async def test_service_add_update_delete(hass: HomeAssistant, loaded, config_dir: Path) -> None:
    events = async_capture_events(hass, "notes_manager_updated")
    await hass.services.async_call(DOMAIN, "add_note", {"title": "Boodschappen", "items": ["Melk", " "]}, blocking=True)
    note = read_notes(config_dir)[0]
    assert note["type"] == "checklist" and note["checklist"] == [{"text": "Melk", "checked": False}]
    await hass.services.async_call(DOMAIN, "update_note", {"note_id": note["id"], "title": "B2"}, blocking=True)
    assert read_notes(config_dir)[0]["title"] == "B2"
    await hass.services.async_call(DOMAIN, "delete_note", {"note_id": note["id"]}, blocking=True)
    await hass.async_block_till_done()
    assert read_notes(config_dir) == []
    assert [e.data["action"] for e in events] == ["add", "update", "delete"]
    assert events[-1].data == {"action": "delete", "note_id": note["id"]}


async def test_reminder(hass: HomeAssistant, config_dir: Path, entry, freezer) -> None:
    when = dt_util.utcnow() + timedelta(minutes=5)
    write_notes(config_dir, [{"id": "n1", "title": "Bel", "content": "tandarts", "images": [PHOTO],
                              "reminder": when.isoformat()}])
    upd = async_capture_events(hass, "notes_manager_updated")
    rem = async_capture_events(hass, "notes_manager_reminder")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.move_to(when + timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(rem) == 1 and rem[0].data["title"] == "Bel" and rem[0].data["content"] == "tandarts"
    assert upd[-1].data["note"]["images"][0].startswith(IMAGE_URL)
    assert read_notes(config_dir)[0]["reminded_at"]


async def test_reminders_stop_on_unload(hass: HomeAssistant, config_dir: Path, entry, freezer) -> None:
    when = dt_util.utcnow() + timedelta(minutes=5)
    write_notes(config_dir, [{"id": "n1", "title": "Bel", "reminder": when.isoformat()}])
    rem = async_capture_events(hass, "notes_manager_reminder")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.move_to(when + timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert rem == []
    assert json.loads((config_dir / "notes_manager_data.json").read_text(encoding="utf-8"))["notes"][0].get("reminded_at") is None
