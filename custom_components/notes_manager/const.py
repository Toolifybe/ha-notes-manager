"""Constants of the Notes Manager integration."""
from datetime import timedelta

DOMAIN = "notes_manager"
EVENT_UPDATED = f"{DOMAIN}_updated"
EVENT_REMINDER = f"{DOMAIN}_reminder"

NOTES_FILE = "notes_manager_data.json"
# Photos as separate files (v4). Before v4 they were data:image text inside NOTES_FILE.
IMAGES_DIR = "notes_manager_images"
IMAGE_URL = "/api/notes_manager/images/"
IMAGE_TYPES = {"jpeg": "jpg", "jpg": "jpg", "png": "png", "gif": "gif", "webp": "webp"}
CONTENT_TYPES = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp"}
# Copy of the notes as they were before v4 (made once, never overwritten).
BACKUP_DIR = "notes_manager_backup_v3"

CARD_URL = "/notes_manager/notes-manager-card.js"
OLD_CARD_URL = "/local/community/ha-notes-manager/notes-manager-card.js"

NOTE_FIELDS = ("title", "content", "color", "type", "checklist", "images",
               "pinned", "reminder", "category", "priority")
# Changing only these does not count as "edited" (no new date, no jumping)
QUIET_FIELDS = ("pinned",)
# A reminder that was missed while HA was off is still sent if it is this recent
MISSED_REMINDER_WINDOW = timedelta(hours=12)

COLORS = ["yellow", "blue", "green", "pink", "purple", "orange"]
TYPES = ["text", "checklist", "numbered"]
PRIORITIES = ["", "low", "medium", "high"]
MAX_IMAGES = 20
MAX_IMAGE_LEN = 4_000_000  # characters of one data:image link (the card makes photos far smaller)
MAX_TEXT_LEN = 100_000
