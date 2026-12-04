"""Setup, YAML import, one-time backup, unload/reload and data safety."""
import json
from pathlib import Path

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.notes_manager.const import BACKUP_DIR, DOMAIN, NOTES_FILE

from .conftest import read_notes, write_notes

NOTE = {"id": "n1", "title": "Boodschappen", "content": "melk", "color": "yellow", "type": "text",
        "checklist": [], "images": ["/local/a.png"], "pinned": True}


@pytest.mark.parametrize("yaml", [None, {}])
async def test_yaml_is_imported_with_repair(hass: HomeAssistant, yaml) -> None:
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: yaml})
    await hass.async_block_till_done()
    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 1
    assert entries[0].state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, "deprecated_yaml")


async def test_no_yaml_no_repair(hass: HomeAssistant, loaded) -> None:
    assert ir.async_get(hass).async_get_issue(DOMAIN, "deprecated_yaml") is None


async def test_v3_notes_without_photos_are_not_rewritten(hass: HomeAssistant, config_dir: Path, entry,
                                                         hass_client) -> None:
    write_notes(config_dir, [NOTE])
    before = (config_dir / NOTES_FILE).read_bytes()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = await hass_client()
    notes = await (await client.get("/api/notes_manager/notes")).json()
    assert notes == [NOTE]
    assert (config_dir / NOTES_FILE).read_bytes() == before


async def test_backup_made_once_and_never_overwritten(hass: HomeAssistant, config_dir: Path, entry) -> None:
    write_notes(config_dir, [NOTE])
    (config_dir / (NOTES_FILE + ".bak")).write_text('{"notes": []}', encoding="utf-8")
    original = (config_dir / NOTES_FILE).read_bytes()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    backup = config_dir / BACKUP_DIR
    assert sorted(p.name for p in backup.iterdir()) == [NOTES_FILE, NOTES_FILE + ".bak"]
    assert (backup / NOTES_FILE).read_bytes() == original

    write_notes(config_dir, [])  # later change
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert (backup / NOTES_FILE).read_bytes() == original


async def test_no_backup_without_notes(hass: HomeAssistant, config_dir: Path, loaded) -> None:
    assert not (config_dir / BACKUP_DIR).exists()


async def test_unload_and_reload(hass: HomeAssistant, loaded, hass_client) -> None:
    client = await hass_client()
    assert (await client.get("/api/notes_manager/notes")).status == 200
    assert await hass.config_entries.async_unload(loaded.entry_id)
    await hass.async_block_till_done()
    assert loaded.state is ConfigEntryState.NOT_LOADED
    assert (await client.get("/api/notes_manager/notes")).status == 503
    from homeassistant.exceptions import ServiceValidationError
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "add_note", {"title": "x"}, blocking=True)
    assert err.value.translation_key == "not_loaded"
    assert await hass.config_entries.async_setup(loaded.entry_id)
    await hass.async_block_till_done()
    assert (await client.get("/api/notes_manager/notes")).status == 200


async def test_remove_keeps_notes(hass: HomeAssistant, config_dir: Path, entry) -> None:
    write_notes(config_dir, [NOTE])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert read_notes(config_dir) == [NOTE]


async def test_damaged_file_is_never_overwritten(hass: HomeAssistant, config_dir: Path, entry) -> None:
    (config_dir / NOTES_FILE).write_text("{kapot", encoding="utf-8")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "add_note", {"title": "x"}, blocking=True)
    assert err.value.translation_key == "file_damaged"
    assert (config_dir / NOTES_FILE).read_text(encoding="utf-8") == "{kapot"


async def test_card_resource_and_static_file(hass: HomeAssistant, loaded, hass_client) -> None:
    client = await hass_client()
    resp = await client.get("/notes_manager/notes-manager-card.js")
    assert resp.status == 200
    assert "CARD_VERSION" in await resp.text()


def test_versions_match() -> None:
    base = Path(__file__).parent.parent
    manifest = json.loads((base / "custom_components/notes_manager/manifest.json").read_text(encoding="utf-8"))
    js = (base / "custom_components/notes_manager/frontend/notes-manager-card.js").read_text(encoding="utf-8")
    assert f'const CARD_VERSION = "{manifest["version"]}";' in js
    assert f"### v{manifest['version']}" in (base / "README.md").read_text(encoding="utf-8")


def test_translations_match_services() -> None:
    import yaml
    base = Path(__file__).parent.parent / "custom_components" / "notes_manager"
    services = yaml.safe_load((base / "services.yaml").read_text(encoding="utf-8"))
    keys = None
    for lang in ("en", "nl"):
        t = json.loads((base / "translations" / f"{lang}.json").read_text(encoding="utf-8"))
        for name, svc in services.items():
            assert set(svc["fields"]) == set(t["services"][name]["fields"]), (lang, name)
        assert {"note_not_found", "empty_title", "file_damaged", "not_loaded"} <= set(t["exceptions"])
        assert "deprecated_yaml" in t["issues"]
        flat = json.dumps(sorted(t)), sorted(t["exceptions"])
        assert keys in (None, flat)
        keys = flat
