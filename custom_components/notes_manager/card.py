"""Serve the dashboard card and register it as a Lovelace resource."""
from __future__ import annotations

import logging
import os
import shutil

from homeassistant.core import HomeAssistant

from .const import CARD_URL, OLD_CARD_URL

_LOGGER = logging.getLogger(__name__)

CARD_FILE = os.path.join(os.path.dirname(__file__), "frontend", "notes-manager-card.js")


def copy_frontend(hass: HomeAssistant) -> None:
    """Keep copying the card to www/community for anyone still using the old manual resource."""
    dst_dir = hass.config.path("www", "community", "ha-notes-manager")
    dst = os.path.join(dst_dir, "notes-manager-card.js")
    try:
        os.makedirs(dst_dir, exist_ok=True)
        shutil.copy2(CARD_FILE, dst)
    except OSError as err:
        _LOGGER.error("Notes Manager: failed to copy frontend JS: %s", err)


async def register_card(hass: HomeAssistant) -> None:
    """Serve the card and add it as a dashboard resource with a version in the
    link, so browsers get the new file after an update (no manual resource)."""
    from homeassistant.helpers.start import async_at_started

    try:
        from homeassistant.components.http import StaticPathConfig
        await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, CARD_FILE, False)])
    except ImportError:  # Home Assistant before 2024.7
        hass.http.register_static_path(CARD_URL, CARD_FILE, False)
    stamp = int(await hass.async_add_executor_job(os.path.getmtime, CARD_FILE))
    url = f"{CARD_URL}?v={stamp}"

    async def add_resource(_hass):
        try:
            await _ensure_resource(hass, url)
        except Exception as err:  # never block the integration for this
            _LOGGER.warning("Notes Manager: could not add the dashboard resource (%s). "
                            "Add %s as a JavaScript module under Dashboards → Resources.", err, CARD_URL)

    async_at_started(hass, add_resource)


async def _ensure_resource(hass: HomeAssistant, url: str) -> None:
    """Create or update the Lovelace resource (storage mode). The old manual
    /local/community/... resource is turned into the new one, so the card
    isn't loaded twice."""
    lovelace = hass.data.get("lovelace")
    resources = getattr(lovelace, "resources", None)
    if resources is None and isinstance(lovelace, dict):
        resources = lovelace.get("resources")
    if resources is None or not hasattr(resources, "async_create_item"):
        _LOGGER.info("Notes Manager: dashboards in YAML mode; add %s as a resource yourself", CARD_URL)
        return
    if not getattr(resources, "loaded", True):
        await resources.async_load()
        resources.loaded = True

    mine = [i for i in resources.async_items()
            if str(i.get("url", "")).split("?")[0] in (CARD_URL, OLD_CARD_URL)]
    if not mine:
        await resources.async_create_item({"res_type": "module", "url": url})
        _LOGGER.info("Notes Manager: resource %s added", url)
        return
    first, *rest = mine
    if first.get("url") != url:
        await resources.async_update_item(first["id"], {"res_type": "module", "url": url})
        _LOGGER.info("Notes Manager: resource updated to %s", url)
    for extra in rest:  # e.g. both the old and the new one
        await resources.async_delete_item(extra["id"])
