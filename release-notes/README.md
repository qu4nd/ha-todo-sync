# Version-specific release notes

GitHub automatically generates the changelog for each release. Add a Markdown file here only when a release needs additional user-facing information that cannot be expressed clearly through the merged pull request titles and descriptions.

## Naming

Name the file after the exact release tag, including the `v` prefix:

- `release-notes/v0.1.41.md`
- `release-notes/v0.2.0b1.md`

The filename must match the version in `custom_components/todo_sync/manifest.json` at publish time.

## Content

Write only the additional Markdown content to append to the generated GitHub release notes. Add headings when useful; the publish workflow does not rewrite or interpret the content.

Example:

```markdown
### Important for existing installations

Existing list items are not modified automatically. To apply the new behavior, remove and re-add the affected To-do Sync configuration entry. This resets its synchronization snapshot, but does not delete list items.
```

## Workflow

1. Add the matching `release-notes/v<version>.md` file in a normal pull request.
2. Merge it into `main` before publishing that version.
3. Run **Prepare release** as usual.
4. When the release is published, the matching file is appended to GitHub's automatically generated notes.

The file is optional. If no matching file exists, the release workflow behaves exactly as before. Keep these notes version-specific and remove obsolete draft files if a release target changes.
