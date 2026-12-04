"""Notes Manager integration for Home Assistant.

Set up from Settings → Devices & services (config entry). The old `notes_manager:`
line in configuration.yaml is imported once and then shows a repair to remove it.

The notes stay in /config/notes_manager_data.json. The first start of v4 copies that
file to /config/notes_manager_backup_v3/ and then moves the photos out of it into
/config/notes_manager_images/ (the notes keep a link to each file).
"""
from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .card import copy_frontend, register_card
from .const import DOMAIN, EVENT_UPDATED
from .services import async_setup_services
from .store import DataFileError, NotesStore, backup_once
from .views import ALL_VIEWS

_LOGGER = logging.getLogger(__name__)

# `notes_manager:` (with or without {}) is still accepted, only to import it.
CONFIG_SCHEMA = vol.Schema({vol.Optional(DOMAIN): vol.Any(None, dict)}, extra=vol.ALLOW_EXTRA)

type NotesManagerConfigEntry = ConfigEntry[NotesStore]


@websocket_api.websocket_command({vol.Required("type"): "notes_manager/subscribe"})
@callback
def _ws_subscribe(hass, connection, msg):
    """Live updates for every logged-in user (plain subscribe_events on a
    custom event is admin-only, so family dashboards never updated)."""
    @callback
    def forward(event):
        connection.send_message(websocket_api.event_message(msg["id"], event.data))

    connection.subscriptions[msg["id"]] = hass.bus.async_listen(EVENT_UPDATED, forward)
    connection.send_result(msg["id"])


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Things that exist once per Home Assistant start: card, API, websocket, actions."""
    await hass.async_add_executor_job(copy_frontend, hass)
    await register_card(hass)
    for view in ALL_VIEWS:
        hass.http.register_view(view())
    websocket_api.async_register_command(hass, _ws_subscribe)
    async_setup_services(hass)

    if DOMAIN in config:
        hass.async_create_task(hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_IMPORT}, data={}))
        ir.async_create_issue(
            hass, DOMAIN, "deprecated_yaml", is_fixable=False, is_persistent=False,
            severity=ir.IssueSeverity.WARNING, translation_key="deprecated_yaml")
    else:
        ir.async_delete_issue(hass, DOMAIN, "deprecated_yaml")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: NotesManagerConfigEntry) -> bool:
    try:
        folder = await hass.async_add_executor_job(backup_once, hass)
    except OSError as err:
        _LOGGER.warning("Notes Manager: could not make the one-time backup (%s)", err)
    else:
        if folder:
            _LOGGER.info("Notes Manager: notes backed up to %s", folder)

    store = NotesStore(hass)
    try:
        await store.move_photos_to_files()
    except DataFileError:
        pass  # already in the log; the card and actions report it and nothing is overwritten
    except OSError as err:  # e.g. disk full: the notes file is unchanged, the photos stay inside it
        _LOGGER.warning("Notes Manager: photos could not be moved to files (%s)", err)

    entry.runtime_data = store
    await store.reminders.schedule()
    entry.async_on_unload(store.reminders.cancel)
    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, store.reminders.cancel))
    store.fire("reload")  # open cards fetch the notes again
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NotesManagerConfigEntry) -> bool:
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Removing the integration never deletes notes or photos."""
    _LOGGER.info("Notes Manager removed; /config/notes_manager_data.json and "
                 "/config/notes_manager_images/ are kept")
