"""Reminders: a callback per note at its reminder time, sent once."""
from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components import persistent_notification
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.util import dt as dt_util

from .const import DOMAIN, EVENT_REMINDER, MISSED_REMINDER_WINDOW

if TYPE_CHECKING:
    from .store import NotesStore


class Reminders:
    def __init__(self, store: NotesStore):
        self.store = store
        self.hass = store.hass
        self._unsubs: dict[str, CALLBACK_TYPE] = {}

    async def schedule(self, data: dict | None = None) -> None:
        """(Re)plan a callback for every reminder that hasn't been sent."""
        from .store import DataFileError

        if data is None:
            try:
                data = await self.store.load()
            except DataFileError:
                return
        self.cancel()
        now = dt_util.now()
        for note in data.get("notes", []):
            when = dt_util.parse_datetime(note.get("reminder") or "") if note.get("reminder") else None
            if not when or note.get("reminded_at"):
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
            if when <= now:
                if now - when <= MISSED_REMINDER_WINDOW:
                    self.hass.async_create_task(self._remind(note["id"]))
                continue
            self._unsubs[note["id"]] = async_track_point_in_time(self.hass, self._make_cb(note["id"]), when)

    @callback
    def cancel(self, _event=None) -> None:
        for unsub in self._unsubs.values():
            unsub()
        self._unsubs = {}

    def _make_cb(self, note_id: str):
        @callback
        def _due(_now):
            self.hass.async_create_task(self._remind(note_id))
        return _due

    async def _remind(self, note_id: str) -> None:
        """Send the reminder once: event (for automations) + HA notification."""
        from .store import DataFileError

        sent: dict = {}

        def mark(data):
            for note in data["notes"]:
                if note.get("id") == note_id and note.get("reminder") and not note.get("reminded_at"):
                    note["reminded_at"] = dt_util.now().isoformat()
                    sent.update(note)

        try:
            await self.store.update(mark)
        except (DataFileError, OSError):
            return
        if not sent:
            return
        text = sent.get("content") or "\n".join(
            f"- {i.get('text', '')}" for i in sent.get("checklist") or [] if isinstance(i, dict))
        self.hass.bus.async_fire(EVENT_REMINDER, {
            "note_id": note_id,
            "title": sent.get("title", ""),
            "content": text,
            "reminder": sent.get("reminder"),
            "category": sent.get("category", ""),
        })
        persistent_notification.async_create(
            self.hass, text or " ", title=f"⏰ {sent.get('title', '')}",
            notification_id=f"{DOMAIN}_{note_id}")
        self.store.fire("update", sent)
