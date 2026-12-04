"""Photos as files: moved once out of the notes file, served only to logged-in users,
deleted when no note uses them any more."""
import base64
from pathlib import Path

from homeassistant.core import HomeAssistant

from custom_components.notes_manager.const import BACKUP_DIR, IMAGE_URL, IMAGES_DIR, NOTES_FILE

from .conftest import JPEG, PHOTO, read_notes, write_notes

SVG = "data:image/svg+xml;base64," + base64.b64encode(b"<svg/>").decode()
BROKEN = "data:image/png;base64,@@@niet-base64@@@"


async def test_photos_moved_to_files_once(hass: HomeAssistant, config_dir: Path, entry, hass_client) -> None:
    write_notes(config_dir, [
        {"id": "n1", "title": "Foto", "images": [PHOTO, "https://example.com/x.jpg", SVG, BROKEN]},
        {"id": "n2", "title": "Zonder", "images": []},
    ])
    original = (config_dir / NOTES_FILE).read_bytes()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # the backup holds the notes exactly as before, photos included
    assert (config_dir / BACKUP_DIR / NOTES_FILE).read_bytes() == original
    images = read_notes(config_dir)[0]["images"]
    assert images[0].startswith(IMAGE_URL) and images[0].endswith(".jpg")
    # anything that cannot become a file safely stays as it was: nothing is lost
    assert images[1:] == ["https://example.com/x.jpg", SVG, BROKEN]
    files = list((config_dir / IMAGES_DIR).iterdir())
    assert len(files) == 1 and files[0].read_bytes() == JPEG

    client = await hass_client()
    resp = await client.get(images[0])
    assert resp.status == 200
    assert resp.headers["Content-Type"] == "image/jpeg"
    assert await resp.read() == JPEG

    # a second start changes nothing
    after = (config_dir / NOTES_FILE).read_bytes()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert (config_dir / NOTES_FILE).read_bytes() == after


async def test_photos_need_login(hass: HomeAssistant, loaded, hass_client, hass_client_no_auth) -> None:
    client = await hass_client()
    note = await (await client.post("/api/notes_manager/notes", json={"title": "f", "images": [PHOTO]})).json()
    link = note["images"][0]
    assert (await client.get(link)).status == 200
    assert (await (await hass_client_no_auth()).get(link)).status == 401
    for bad in ("../notes_manager_data.json", "abc.jpg", "0" * 32 + ".svg", "0" * 32 + ".jpg"):
        assert (await client.get(IMAGE_URL + bad)).status in (400, 404), bad


async def test_new_photo_becomes_file_and_event_stays_small(hass: HomeAssistant, loaded, config_dir: Path,
                                                            hass_client) -> None:
    from pytest_homeassistant_custom_component.common import async_capture_events

    events = async_capture_events(hass, "notes_manager_updated")
    client = await hass_client()
    note = await (await client.post("/api/notes_manager/notes", json={"title": "f", "images": [PHOTO]})).json()
    assert note["images"][0].startswith(IMAGE_URL)
    await hass.async_block_till_done()
    ev = events[-1].data
    assert ev["note"]["images"] == note["images"] and ev["images_changed"] is True
    assert len(str(ev)) < 2000
    assert PHOTO not in (config_dir / NOTES_FILE).read_text(encoding="utf-8")


async def test_unused_files_are_deleted(hass: HomeAssistant, loaded, config_dir: Path, hass_client) -> None:
    client = await hass_client()
    a = await (await client.post("/api/notes_manager/notes", json={"title": "a", "images": [PHOTO, PHOTO]})).json()
    one, two = a["images"]
    folder = config_dir / IMAGES_DIR
    assert {p.name for p in folder.iterdir()} == {one.rsplit("/", 1)[1], two.rsplit("/", 1)[1]}

    # a copy of the note (Duplicate) links to the same file
    b = await (await client.post("/api/notes_manager/notes", json={"title": "b", "images": [one]})).json()

    # remove a photo from note a: `two` is gone, `one` is still used by both
    await client.put(f"/api/notes_manager/notes/{a['id']}", json={"images": [one]})
    assert {p.name for p in folder.iterdir()} == {one.rsplit("/", 1)[1]}

    # delete note a: `one` stays, note b still uses it
    assert (await client.delete(f"/api/notes_manager/notes/{a['id']}")).status == 200
    assert (await client.get(one)).status == 200

    # delete note b: nothing uses `one` any more
    assert (await client.delete(f"/api/notes_manager/notes/{b['id']}")).status == 200
    assert list(folder.iterdir()) == []
