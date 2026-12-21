# Contributing to To-do Sync

Thanks for your interest in contributing! To-do Sync is a small Home Assistant integration, and focused changes are usually easier to review and maintain than broad refactorings.

## Development setup

The project tests run with Python 3.13 and Home Assistant's custom-component test helpers.

1. Clone the repository and enter its directory.
2. Create and activate a virtual environment.
3. Install `uv` and the test dependencies:

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   python -m pip install uv
   uv pip install -r requirements_test.txt
   ```

   On Windows, activate the environment with `.venv\\Scripts\\activate`.

4. Run the lint checks and test suite from the repository root:

   ```bash
   ruff check .
   PYTHONPATH=. pytest -q
   ```

The GitHub Actions validation workflow runs the same Ruff and pytest checks, followed by Home Assistant's hassfest validation. HACS validation runs when repository or integration metadata changes (and on pushes to `main`, scheduled runs, and manual runs).

## Project structure

- `custom_components/todo_sync/__init__.py`: Home Assistant integration entry points and config-entry setup, reload and unload lifecycle.
- `custom_components/todo_sync/syncer.py`: runtime coordination and the synchronization workflow, including provider reads and writes, event handling and snapshot-based change resolution.
- `custom_components/todo_sync/models.py`: typed to-do item models and normalized item identity.
- `custom_components/todo_sync/status.py`: synchronization state and status model.
- `custom_components/todo_sync/storage.py`: persisted synchronization data, snapshots, serialization and storage migration.
- `custom_components/todo_sync/policy.py`: retry scheduling and empty-list confirmation decisions.
- `custom_components/todo_sync/const.py`: integration domain, configuration keys and shared constants.
- `custom_components/todo_sync/config_flow.py`: initial list selection, immutable title-handling mode, and periodic interval options.
- `custom_components/todo_sync/button.py`: the per-configuration **Sync now** button.
- `custom_components/todo_sync/sensor.py`: the per-configuration diagnostic synchronization-status sensor.
- `custom_components/todo_sync/manifest.json`: Home Assistant and HACS integration metadata.
- `custom_components/todo_sync/translations/`: English and German UI strings.
- `tests/`: automated tests for synchronization scenarios, integration lifecycle, item models, status, storage and synchronization policies.

## Synchronization model

To-do items are matched by the combination of normalized name and description. Leading/trailing whitespace is removed from each field and matching is case-insensitive. Items with the same name but different descriptions are independent; exact duplicates (same normalized name and description) are treated as one logical item. The integration stores a snapshot of the last successfully synchronized state and compares both current lists against it (a three-way comparison).

Title interpretation is based on list capabilities, not provider identity. A list with separate-description support may parse its title according to the configured mode (\`legacy\`, \`none\`, \`hyphen\`, or \`colon\`) when its native description is empty. A non-empty native description always takes precedence. A list without separate-description support contributes its complete title as one name; arbitrary titles on such a list are never split. When writing a name/details pair to a list without details, the integration serializes both fields into one title. The saved snapshot restores the original pair when that exact serialized title is read back. If a title-only list contributes an item that is not known to the snapshot, its complete title remains the name when copied to a details-capable list.

This rule applies in both directions and does not depend on the provider brand. In particular, cover all four source/destination combinations in tests: details → details, details → title-only, title-only → details, and title-only → title-only. For title-only input, a delimiter in the text is never sufficient evidence that the user intended a separate description.

\`legacy\` splits at the first space; \`none\` keeps the full title as the name; \`hyphen\` splits at a hyphen (\`-\`) surrounded by whitespace; and \`colon\` splits at a colon (\`:\`) surrounded by whitespace. Both sides must be non-empty. Compact or partially spaced separators remain intact, protecting names such as \`low-fat milk\` and \`AC:DC\`. Outgoing titles use canonical formatting (\`name - description\` or \`name : description\`); Legacy and No split use a space. The mode is fixed when the config entry is created; changing it requires removing and recreating the entry, which resets its synchronization snapshot. Review both lists before re-enabling synchronization after changing the mode.

This snapshot is important: it records the last common set of open items. It lets the integration distinguish a newly added item from an item removed on one side. The integration reads the open list only: Home Assistant's `todo.get_items` default status is `needs_action`. An item that is completed or deleted is therefore absent from the active-list result, and either action is synchronized as removal from the other list. Completed provider history is outside the synchronization scope.

A few behaviors are intentional:

- Both lists are read before any changes are applied. A failed read must not be interpreted as an empty list.
- Only open items are read. Completed provider history is not fetched, compared, or synchronized.
- Completing or deleting an open item both remove it from the active list; the absence is propagated to the other list. Duplicate cleanup is the exception: it completes only extra occurrences while retaining one open occurrence of the logical item.
- If a list appears completely empty while the snapshot still contains open items, synchronization is held back for six minutes to guard against a transient or incomplete provider read. If the list is still empty after that confirmation window, the empty result is accepted. Partial deletions are synchronized immediately; there is no item-count or percentage threshold.
- Read and write failures are retried with bounded exponential backoff, starting at 30 seconds and capped at 300 seconds. Failed item writes keep their previous snapshot value so the next run can detect and retry the outstanding change.

Please preserve these safety properties when changing the synchronization flow. Add a regression test whenever a change affects conflict resolution, deletion handling, snapshots, or retries.

## Preparing releases

Releases are prepared manually through the **Prepare release** GitHub Actions workflow on `main`. Choose the release channel and, when starting a new version target, the version component to bump:

- **Stable:** From a stable manifest version, increments the selected component as before. If the manifest currently contains a beta version, it finalizes that same target version without the beta suffix.
- **Beta:** From a stable manifest version, starts a beta series for the selected next version target. Further beta preparations for that target increment the highest existing beta tag (`b1`, `b2`, and so on); existing tags are never reused. Beta releases are published as GitHub pre-releases so HACS users must explicitly opt in.

The workflow opens a manifest-only release pull request. Existing validation and automatic merge protections apply, after which the publish workflow creates the matching tag and GitHub release and uploads the integration ZIP. There are no nightly builds or automatic beta releases after ordinary merges. A stable release after a beta series uses the same target version without its beta suffix.

Optional version-specific release notes can be added as `release-notes/v<version>.md` on `main` before publishing (for example, `release-notes/v0.1.41.md`). The publish workflow appends this file to GitHub's automatically generated notes when it exists. If no matching file exists, the release is published with the generated notes only. See [`release-notes/README.md`](release-notes/README.md) for details.

## Making a change

- Keep changes focused and avoid provider-specific behavior unless there is a demonstrated compatibility need.
- Prefer comments that explain *why* a decision or safety check exists; avoid comments that merely repeat the code.
- Update the English and German translations together when changing user-facing configuration strings.
- Update the README when user-visible behavior, setup steps, limitations, or examples change. Keep the capability-based explanation consistent across the feature summary, setup instructions, examples, and limitations.
- For title parsing changes, test all four combinations of source and destination list capabilities, native non-empty descriptions, each parsing mode, snapshot round-trips, and duplicate cleanup. Include regression cases for title-only names that contain configured delimiters.
- Add or adjust tests for behavior changes. Do not weaken an assertion merely to make a failing test pass; first verify that the test exercises the intended code path.
- Run `ruff check .` and `PYTHONPATH=. pytest -q` before opening a pull request.

Contributions are welcome through pull requests. Please use a pull request to propose any change; direct commits to the project are not part of the contribution workflow. Each pull request should address one focused change, explain the motivation and user-visible impact, and describe the tests or validations performed. If a change is based on provider-specific behavior, include the provider and a reproducible description. Submitting a pull request does not guarantee that it will be accepted or merged.
