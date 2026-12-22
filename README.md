<div align="center">

<img src="custom_components/todo_sync/brand/icon.png" width="110" alt="To-do Sync icon">

# To-do Sync for Home Assistant

**Event-driven and periodic bidirectional sync between two Home Assistant `todo` entities.**  
*Purpose-built for **Bring!** ⇄ **Alexa Shopping List**. Designed for Home Assistant To-do entities; compatibility depends on the capabilities and behavior of each provider.*

![Version](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fqu4nd%2Fha-todo-sync%2Fmain%2Fcustom_components%2Ftodo_sync%2Fmanifest.json&query=%24.version&label=version&color=blue&style=for-the-badge)
[![Listed in the Home Assistant Marketplace](https://img.shields.io/badge/Marketplace-Listed-41BDF5.svg?style=for-the-badge)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=qu4nd&repository=ha-todo-sync&category=integration)
[![HA Version](https://img.shields.io/badge/Home%20Assistant-2025.8.0%2B-41BDF5?style=for-the-badge&logo=home-assistant&logoColor=white)](https://www.home-assistant.io/)
[![IoT Class](https://img.shields.io/badge/IoT%20Class-Local%20Push-success?style=for-the-badge)](https://www.home-assistant.io/blog/2016/02/12/classifying-the-internet-of-things/)
[![License](https://img.shields.io/github/license/qu4nd/ha-todo-sync?style=for-the-badge)](LICENSE)
[![Privacy](https://img.shields.io/badge/Privacy-Local%20Only-success?style=for-the-badge&logo=homeassistant&logoColor=white)](#-privacy--your-data-stays-yours)

[**🐛 Report Issue**](https://github.com/qu4nd/ha-todo-sync/issues)

</div>

---

## ✨ Features

* 🔄 **True Two-Way Sync:** Adding an item or removing/completing an open item on either list is mirrored on the other, using a persistent three-way state snapshot.
* ⚖️ **Smart Quantity & Details Bridging:** Automatically translates between lists *with* and *without* separate item descriptions. Items with the same name but different details remain separate. Title parsing can be configured per list pair (Legacy, No split, Hyphen, or Colon). On description-capable lists, safely addressable mode-parsed open items are normalized in place to separate names and descriptions; existing native descriptions always take precedence. For title-only lists, reverse parsing is enabled only in the Hyphen and Colon modes when the counterpart supports descriptions; Legacy and No split keep the complete title. If neither list supports descriptions, titles remain whole. The selected mode is fixed for that config entry.
* ⚡ **Event-Driven + Periodic:** Reacts to Home Assistant list-change events (with a `3 s` debounce) and runs a configurable periodic fallback (`1–1440 min`, default `5 min`). End-to-end sync speed also depends on how quickly each provider updates its Home Assistant entity.
* 🔘 **Ad-Hoc Sync Button:** Exposes a `Sync now` button entity per list pair for dashboards or custom automations.
* 📊 **Synchronization Status:** Exposes a diagnostic sensor per list pair with the current sync state, last successful sync, last error timestamp, and number of changed items.
* 🛡️ **Empty-List Safety Brake:** Protects your lists against faulty cloud reads. If a list appears completely empty while the snapshot still contains open items, the sync holds back for `6 minutes` to verify the empty result isn't a temporary API glitch. Partial deletions are synchronized immediately.
* 📝 **Open-List Synchronization:** Only currently open items are read and synchronized. Completing an item or deleting it both remove it from the active list, so either action is mirrored on the other list. Duplicate cleanup is the deliberate exception: it completes only extra occurrences while retaining one open occurrence, so the logical item remains active. Provider completion history is outside the synchronization scope.
* 🧹 **Automatic Duplicate Cleanup:** Enabled by default for new setups. Completes extra open copies of the same logical item on each list, keeping one open occurrence. Existing configurations retain their current setting. Each extra occurrence must have a unique provider UID; if a provider cannot identify it safely, the sync stops before making changes and the option can be disabled for that list pair.
* 🌐 **100% UI Configured:** Full Config Flow & Options Flow support with English and German translations. Zero YAML required.

---

### Provider examples

The following Home Assistant integrations expose to-do entities that can be used with To-do Sync. This list is illustrative, not an exhaustive compatibility matrix or a guarantee for every provider version and configuration. Two-way synchronization requires the selected entities to support creating, updating, and deleting items. To-do Sync checks the advertised `supported_features` before writes; when that metadata is missing or incomplete, Home Assistant's service response remains authoritative. Description support is optional. When duplicate cleanup is enabled, stable item UIDs are required to identify extra copies safely; the option can be disabled for providers that do not expose them.

| Home Assistant integration | To-do list |
| :--- | :--- |
| **Local To-do** | Home Assistant local list |
| **Bring!** | Bring! shopping list |
| **Alexa** | Alexa Shopping List |
| **Mealie** | Mealie shopping list |
| **CalDAV** | Nextcloud To-do |

## 🔒 Privacy – Your Data Stays Yours

**To-do Sync runs locally inside your Home Assistant instance.** It does not connect to Bring!, Amazon, or any other provider directly. It only accesses the two Home Assistant `todo` entities you select, using Home Assistant's built-in services.

- **No account access:** The integration never asks for or accesses your Bring! or Amazon credentials, account profiles, or login data.
- **No external data transfer:** It does not send your list contents, personal data, or usage information to the developer or to any external server.
- **Local storage only:** The synchronization snapshot is stored in Home Assistant's own local storage.

Your existing Home Assistant provider integrations may still communicate with their respective cloud services. To-do Sync itself does not see or handle their account credentials or communicate with those services.

**No cloud service. No tracking. No account access. Just local synchronization.**

---

## 🧠 How Item Names & Details Are Bridged

Lists can support separate details or store only a single title. This is a capability of each list, independent of its provider. **To-do Sync** uses the configured title-parsing mode only when reading a list that supports separate details and the native description is empty:

- **First word (Legacy)** (default): The first word becomes the item name; everything after the first space becomes the description.
- **No split:** The complete title remains the item name and no description is extracted.
- **Hyphen separator:** Split only at a hyphen (\`-\`) surrounded by whitespace, for example \`Red Peppers - 5\`.
- **Colon separator:** Split only at a colon (\`:\`) surrounded by whitespace, for example \`Red Peppers : 5\`.

A native, non-empty description always takes precedence over title parsing. Compact or partially spaced separators are not guessed; names such as \`low-fat milk\` and \`AC:DC\` remain intact. Both parts must be non-empty for a split to be accepted. On lists that support descriptions, an open item parsed from its title is then normalized in place to a separate name and description when it can be addressed safely. To-do Sync prefers the provider UID; without one, both the original and resulting titles must be unique. Ambiguous entries are left unchanged rather than risking an update to the wrong item.

A list without separate-description support stores the combined title (for example, `Pizza - 4 Käse`), while a description-capable counterpart stores the same logical item as name `Pizza` plus description `4 Käse`. Both representations resolve to the same `(name, description)` identity, including when an older snapshot stored the complete title. Reverse parsing of title-only input is enabled only for the Hyphen and Colon modes. A matching whitespace-surrounded separator is required, so `Test - 1` can synchronize as name `Test` with details `1`. Legacy and No split keep the complete title intact. If neither list supports separate descriptions, titles remain whole. Unknown capability metadata is treated conservatively and does not enable parsing.

The mode is selected during setup and cannot be changed later. To use another mode, remove the config entry and set it up again; the integration starts with a fresh synchronization snapshot. The lists themselves are not deleted, but their contents are reconciled using the newly selected interpretation. Review both lists before enabling synchronization again.


The examples below illustrate all four combinations of list capabilities. Parsing is applied when the source list supports separate descriptions. For a title-only source, parsing is additionally enabled only in Hyphen and Colon mode when the counterpart supports separate descriptions and the configured separator is present. Legacy and No split keep the complete title. The native description must be empty.

| Source list | Destination list | Input | Result |
| :--- | :--- | :--- | :--- |
| With details | With details | Name `Eggs`, details `6` | Name `Eggs`, details `6` |
| With details | Without details | Name `Eggs`, details `6` | One title: `Eggs - 6` (Hyphen mode) |
| Without details | With details | Title `Eggs - 6` | Name `Eggs`, details `6` (Hyphen mode) |
| Without details | Without details | Title `Eggs - 6` | Title remains `Eggs - 6` |

For a list with description support, the selected mode controls title-only input when the native description is empty:

| Mode | Input title | Parsed name | Parsed details |
| :--- | :--- | :--- | :--- |
| Legacy | `Eggs 6` | `Eggs` | `6` |
| No split | `Eggs 6` | `Eggs 6` | *(empty)* |
| Hyphen | `Eggs - 6` | `Eggs` | `6` |
| Colon | `Eggs : 6` | `Eggs` | `6` |

A native, non-empty description always takes precedence over parsing. For example, title `Eggs - 6` with native description `Organic` remains name `Eggs - 6`, details `Organic`. Hyphen and Colon require whitespace on both sides of the delimiter; `low-fat milk`, `AC:DC`, `Eggs-6`, and `Eggs -6` are not split. Both parsed parts must be non-empty.

When a name/details pair is sent to a list without description support, the pair is serialized into one title. The saved synchronization snapshot restores the original pair when that exact title is read back. This also protects a title-only item such as `Pizza - Four Cheese`: if the snapshot knows it as a complete name with no details, it is not reinterpreted as a name/details pair on the return trip. Items with the same name and different details, such as `Pizza` / `Four Cheese` and `Pizza` / `Four Seasons`, remain distinct.

If Home Assistant does not explicitly advertise description support for either list, To-do Sync does not parse titles from either list. The mode is selected during setup and cannot be changed later. To use another mode, remove the config entry and set it up again; the integration starts with a fresh synchronization snapshot. The lists themselves are not deleted, but their contents are reconciled using the newly selected interpretation. Review both lists before enabling synchronization again.

---

## 📦 Installation

> [!IMPORTANT]
> **Minimum Home Assistant version: 2025.8.0.** This is the first release that includes the `OptionsFlowWithReload` API used by To-do Sync. The integration requires at least two existing `todo` entities. CI currently tests against the current Home Assistant test dependency; it does not run a separate version matrix against this minimum.

### Home Assistant 2026.11.0 and newer: built-in Marketplace (Recommended)

1. Open **Settings** → **Marketplace**.
2. Search for **To-do Sync**, open its repository page, and select **Install**.
3. The Marketplace opens the integration setup flow after installation; a restart is not required for a first install. After installing an update, restart Home Assistant to apply it.

The Marketplace is built into Home Assistant starting with 2026.11. Catalog repositories can be browsed, installed, and updated without connecting a GitHub account.

#### Add a custom repository or fork

To install a repository that is not in the catalog, or a fork:

1. Open **Settings** → **Marketplace** → **Add from link**.
2. Enter `https://github.com/qu4nd/ha-todo-sync` (or the URL of your fork) and select **Add**.
3. If asked, select **Integration** as the content type, then open the repository page and select **Install**.

Adding a custom repository requires a GitHub connection. This is not needed to install To-do Sync from the catalog.

### Home Assistant 2026.10.0 and older: HACS

1. Install and configure HACS if it is not already installed.
2. Open **HACS** → **Integrations**, search for **To-do Sync**, and select **Download**.
3. Restart Home Assistant.
4. Go to **Settings** → **Devices & services** → **Add integration**, then search for **To-do Sync**.

If the repository is not available in the HACS catalog, open **⋮** → **Custom repositories**, add `https://github.com/qu4nd/ha-todo-sync` with category **Integration**, and install it.

### Optional beta releases

Stable releases are installed by default. To opt in to pre-releases:

- **Marketplace (2026.11.0+):** Open the To-do Sync Marketplace device page under **Settings** → **Devices & services** → **Marketplace**, enable the **Pre-release** entity, then turn on its switch.
- **HACS (2026.10.0 and older):** Enable pre-release versions for this repository in HACS.

Beta releases are published deliberately for selected changes; they are not generated automatically after every merge. Users who do not opt in continue receiving stable releases only. A stable release following a beta series uses the same target version without the beta suffix.

### Manual Installation

Copy the `custom_components/todo_sync` folder into your Home Assistant `<config>/custom_components/todo_sync` directory and restart Home Assistant.

---

## ⚙️ Setup & Configuration

[![Open your Home Assistant instance and start setting up a new integration of a specific brand.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=todo_sync)

1. If the setup flow did not open automatically after a Marketplace install, go to **Settings** → **Devices & services** → **Add integration** → search for **To-do Sync**. After a HACS installation, this step is required.
2. Select **List A** and **List B** (must be two different `todo` entities), then configure the synchronization options in the same setup dialog.
3. The sync interval defaults to `5 minutes` (range `1–1440 min`). Title parsing defaults to **First word (Legacy)**; you can also choose **No split**, **Hyphen separator**, or **Colon separator**. Parsing is applied to lists that explicitly advertise separate-description support. For a title-only list, reverse parsing is enabled only in Hyphen or Colon mode when its counterpart advertises description support and the configured separator is present. Legacy and No split keep the complete title. A non-empty native description always takes precedence; if neither list advertises support, titles remain whole. Duplicate cleanup is enabled by default for new setups. Before each synchronization, To-do Sync checks the currently open items on both lists and marks additional open occurrences of the same logical item as completed, keeping one open occurrence per list. Matching uses the normalized item name and description (case-insensitive; surrounding whitespace is ignored). Each extra occurrence must have a unique provider UID so it can be addressed safely. If a provider does not expose a unique UID or the cleanup cannot be verified, that sync run is stopped before normal synchronization continues; disable the option for that list pair if the provider cannot safely address duplicates. Existing configurations keep their previously stored setting and are not switched on by this change. Previously completed provider history is not fetched or modified.
4. You can change the sync interval and duplicate-cleanup setting later by clicking **Configure** on the integration entry. The title-handling mode is fixed for the lifetime of the config entry; to choose another mode, remove the entry and set it up again.

<p align="center">
  <img src="images/configuration.jpg" width="360" alt="To-do Sync configuration dialog showing the two selected to-do lists">
</p>

---

## 📊 Synchronization Status

To-do Sync creates a diagnostic sensor for each configured list pair. The sensor is available alongside the integration's other entities and shows the latest synchronization state:

<p align="center">
  <img src="images/synchronization-status.jpg" width="540" alt="To-do Sync device page showing the Sync Now button and successful synchronization status">
</p>

| State | Meaning |
| :--- | :--- |
| `idle` | No synchronization is currently running and no safety hold is active. |
| `syncing` | A synchronization run is in progress. |
| `retrying` | A transient title-normalization read-back has not caught up yet; the integration is waiting to retry. This is not a terminal sync error. |
| `waiting` | One of the configured to-do entities is missing or currently `unknown`/`unavailable`; synchronization is paused until it becomes available. |
| `held_back` | A completely empty list is being verified against the last snapshot; no list changes are applied during this hold. |
| `success` | The latest run completed successfully. |
| `error` | The latest run encountered a read failure, write failure, invalid provider item data, or another unexpected error. |

Automations that evaluate the sensor state should account for the additional `retrying`, `waiting`, and `held_back` states. The sensor also exposes these attributes:

- `last_success`: Timestamp of the last fully successful synchronization.
- `last_error`: Timestamp of the latest synchronization error.
- `synced_items`: Number of items successfully created, updated, or removed in the latest run.
- `last_error_type`: Technical error category (for example, `WriteError`, `UnsupportedTodoOperationError`, `TodoListReadError`, `DuplicateCleanupError`, or `InvalidItemIdentityError`).
- `waiting_entity`: Entity ID of the to-do list that is preventing synchronization while the sensor is in `waiting`; `None` otherwise.
- `waiting_state`: Observed state of that entity (`missing`, `unknown`, or `unavailable`); `None` otherwise.

Status history is stored locally and restored after a Home Assistant restart. A run that was interrupted by a restart is restored as `idle`, not as actively syncing. An active `held_back` state is restored; because the confirmation timer is in memory, the verification window starts again when the lists are checked after restart. The safety brake applies only when a list is completely empty while open items remain in the snapshot; partial deletions are not delayed. A held-back run does not update `last_success`. The sensor exposes the affected entity ID and its observed state only while synchronization is in the `waiting` state, through `waiting_entity` and `waiting_state`. It does not expose item names, descriptions, or task contents.

---

## 🤖 Pro-Tip: Fast Sync Automation

Some source integrations refresh their Home Assistant entities periodically rather than immediately. To request a refresh before syncing, you can use the provided `button` entity alongside `homeassistant.update_entity` (where supported by the provider). The integration reacts to the resulting Home Assistant state changes; it cannot make a provider fetch external changes faster than that provider allows.

Replace the placeholder entity IDs below with the actual entity IDs from your Home Assistant instance:

```yaml
alias: 'Shopping List: Force Refresh & Sync'
triggers: []
actions:
  - action: homeassistant.update_entity
    data:
      entity_id:
        - todo.YOUR_FIRST_LIST
        - todo.YOUR_SECOND_LIST
  - delay: '00:00:02'
  - action: button.press
    target:
      entity_id: button.YOUR_SYNC_NOW_BUTTON
```

---

## ⚠️ Synchronization Details & Limitations

### Provider write delays

Some providers update their Home Assistant entity state asynchronously after a service call. To avoid interpreting an old provider read as a new change, To-do Sync keeps a local pending-write expectation for the destination item for up to **10 minutes**. While the destination still shows the exact pre-write value and the source still matches the expected new value, that stale destination read is ignored. The expectation is cleared when the destination reflects the write, when a different value indicates a genuine edit/conflict, or when the time window expires. Failed writes never create an expectation. Pending expectations are stored locally alongside the synchronization snapshot and restored after a restart.

Snapshots are written only when their persisted data changes. Transient `syncing` sensor updates remain in memory; final status changes are persisted with a short delayed save to coalesce writes. A snapshot is flushed during unload after any in-flight sync has finished.

* **Concurrent Changes:** The sync compares both lists with the last common snapshot. If both sides changed the same identity and now differ, the most recent Home Assistant state-change event is the tie-breaker; events within the `3 s` debounce window are coalesced, so the last event takes priority. Runs without a list-specific trigger (for example, the periodic fallback) prefer List A. In ordinary Home Assistant to-do data, names and descriptions form the identity, so renaming the same item differently on both lists produces two separate new identities rather than a single in-place conflict. A delete on one side and completion on the other preserves completed provider history without mirroring that history.
* **Item Addressing:** Cross-list identity is the normalized item name plus description; provider UIDs are not shared between lists and are used only to address an item on its own provider. Writes prefer a UID. A title is used as a fallback only when it is unique in that destination list; ambiguous duplicate titles without UIDs are rejected rather than risking a change to the wrong item.
* **Open-List State:** Only open items returned by Home Assistant's `todo.get_items` service are part of the synchronization model. The last common snapshot lets the integration distinguish a newly added item from an item removed on one side. Completing and deleting an item have the same effect here: the item is no longer open and is removed from the other active list as well. Completed-item history is not synchronized.
* **Renaming Items:** Changing an item's name or description is processed as a deletion of the old name/details pair + creation of the new pair.
* **Duplicate Entries:** Entries with the same normalized name and description (case-insensitive; surrounding whitespace is ignored) are treated as one logical item. Duplicate cleanup is enabled by default for new setups and marks additional open occurrences as completed. It requires a unique provider UID for each extra occurrence; if that is unavailable, the run stops safely and the option can be disabled. The Home Assistant sync model does not preserve duplicate multiplicity.
* **Title parsing and list capabilities:** The configured mode is applied when a list explicitly advertises separate-description support and has an empty native description. Safely addressable open items parsed from their title are normalized in place to separate name and description fields; existing native descriptions are never overwritten, and ambiguous entries without safe addressing are left unchanged. For a title-only list, the mode is applied only in Hyphen or Colon mode when its counterpart advertises separate-description support and the configured separator is present. **First word (Legacy)** splits at the first whitespace: the first word becomes the name and the remainder becomes details. **No split** keeps the complete title as the name. **Hyphen** and **Colon** split at the first matching delimiter only when whitespace appears on both sides (for example, `Eggs - 6` or `Eggs : 6`). Compact or partially spaced forms such as `low-fat milk`, `AC:DC`, `Eggs-6`, and `Eggs -6` remain intact. Both sides must be non-empty. If neither list advertises description support, complete titles remain intact. Unknown capability metadata does not enable parsing. A native non-empty description always takes precedence. The integration does not infer product names or quantities.
* **Parentheses:** Parentheses in item names are not treated specially.

---

## 🔍 Troubleshooting & Debug Logging

If `todo.get_items` fails or returns a malformed response without a valid `items` list, the run is treated as a read failure: no list changes are applied, the snapshot is left untouched, and a bounded retry is scheduled. If either configured `todo` entity is missing, `unknown`, or `unavailable`, the sensor enters `waiting`, identifies the affected entity through its diagnostic attributes, and pauses synchronization. The integration retries every `30 seconds` and resumes automatically when both entities are available again. A warning is logged only when the unavailable condition or affected entity changes, avoiding repeated identical warnings. At startup, the integration uses the same waiting behavior until both `todo` entities are available. Debug logging provides privacy-safe operational context through stable `sync_event` and `category` fields, including run start counts, copy/delete direction, pending-write outcomes, and retry timing. Error categories distinguish `read_failure`, `write_failure`, `unsupported_operation`, `duplicate_cleanup_failure`, `invalid_identity`, and unexpected failures; the empty-list safety brake is logged separately as `empty_list_guard`. Invalid provider records with missing, empty, or malformed identity data fail the run safely instead of being interpreted as deletions. Write-failure logs include the attempted operation, exception type, and a concise exception message (truncated to 200 characters). Before logging, known item titles, names, and descriptions from the synchronization snapshot and destination item are redacted. Provider integrations may format or transform values in ways that cannot be recognized by this redaction, so review logs before sharing them publicly. Tracebacks and full service payloads are not logged. Other diagnostic events use aggregate or structural information and do not intentionally include task contents. While the sensor is in `waiting`, the affected entity ID is exposed through `waiting_entity` and `waiting_state`; warning logs identify the affected list as A or B without printing its entity ID. The synchronization snapshot is stored locally in Home Assistant. To inspect this diagnostic information, enable debug logging:

**Option A: Temporary via UI**  
Go to **Developer tools** → **Actions** → call `logger.set_level`:

```yaml
action: logger.set_level
data:
  custom_components.todo_sync: debug
```

**Option B: Permanent in `configuration.yaml`**

```yaml
logger:
  logs:
    custom_components.todo_sync: debug
```

Check **Settings** → **System** → **Logs** and filter for `todo_sync`. Debug output is intended to explain synchronization flow and aggregate outcomes, not to expose individual list entries.

---

## 📄 License

Distributed under the **MIT License**.
