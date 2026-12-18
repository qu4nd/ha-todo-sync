"""Constants for To-do Sync."""

DOMAIN = "todo_sync"
CONF_LIST_A = "list_a"
CONF_LIST_B = "list_b"
CONF_INTERVAL = "interval"
CONF_REMOVE_DUPLICATES = "remove_duplicates"
# Keep the old key for reading existing config entries and stored data.
CONF_SPLIT_TITLE = "split_title"
CONF_TITLE_SPLIT_MODE = "title_split_mode"

TITLE_SPLIT_MODE_LEGACY = "legacy"
TITLE_SPLIT_MODE_NONE = "none"
TITLE_SPLIT_MODE_HYPHEN = "hyphen"
TITLE_SPLIT_MODE_COLON = "colon"
TITLE_SPLIT_MODES = (
    TITLE_SPLIT_MODE_LEGACY,
    TITLE_SPLIT_MODE_NONE,
    TITLE_SPLIT_MODE_HYPHEN,
    TITLE_SPLIT_MODE_COLON,
)
CONF_RESET_SYNC_STATE = "reset_sync_state"
SCAN_INTERVAL_MINUTES = 5
DEBOUNCE_SECONDS = 3
STORAGE_VERSION = 1

PENDING_WRITE_SECONDS = 600
DONE = "completed"
OPEN = "needs_action"
