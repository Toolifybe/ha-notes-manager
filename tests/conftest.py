"""Shared fixtures: a Home Assistant test instance with its own empty /config folder."""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant

from custom_components.notes_manager.const import DOMAIN, NOTES_FILE

pytest_plugins = "pytest_homeassistant_custom_component"


if sys.platform == "win32":
    # On Windows the asyncio event loop needs a local socket pair, which the HA test
    # plugin blocks. Only there the block is switched off; CI (Linux) keeps it.
    import pytest_socket

    pytest_socket.disable_socket = lambda *args, **kwargs: None

    # aiodns (used by the HTTP test client) needs a SelectorEventLoop on Windows.
    import asyncio

    from homeassistant.runner import HassEventLoopPolicy

    HassEventLoopPolicy._loop_factory = asyncio.SelectorEventLoop

    # pycares starts one lasting helper thread the first time a DNS channel closes; start it
    # now so the cleanup check of the first test with an HTTP client does not count it.
    import gc

    import pycares

    pycares.Channel().close()
    gc.collect()


# A real (tiny) JPEG header + padding, as the card would send it
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 2000
PHOTO = "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load integrations from custom_components (this repo comes first on the path)."""
    import custom_components

    repo = str(Path(__file__).parent.parent / "custom_components")
    if repo not in custom_components.__path__:
        custom_components.__path__.insert(0, repo)


@pytest.fixture(autouse=True)
def config_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    """Data files go to a temporary folder, never to a real /config."""
    hass.config.config_dir = str(tmp_path)
    return tmp_path


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    config_entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, title="Notes Manager")
    config_entry.add_to_hass(hass)
    return config_entry


@pytest.fixture
async def loaded(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def write_notes(config: Path, notes: list) -> None:
    (config / NOTES_FILE).write_text(json.dumps({"notes": notes}, ensure_ascii=False), encoding="utf-8")


def read_notes(config: Path) -> list:
    return json.loads((config / NOTES_FILE).read_text(encoding="utf-8"))["notes"]
