# Agent Instructions ({{project_name}})

This directory is an **Obsidian PM & Project Brain** vault managed by the global `obpm` CLI.

## Mandatory Protocol

1. **Load context first:** Run `obpm context --format markdown` at the start of every session to read the project schema, wiki areas, current live state, and project-specific rules from `Project.md`.
2. **Use `obpm` for PM state changes:** Never hand-edit frontmatter counters, `stage`, `role`, or `progress` manually — use `obpm new`, `obpm update`, `obpm status`, `obpm complete`, `obpm wiki-sync`, and `obpm sync`.
3. **Respect human gates & project rules:** Follow the **Agent Rules & Human Gates** section in `Project.md` without exception.
4. **Keep the vault healthy:** After structural changes to `Project.md`, run `obpm sync` and `obpm doctor`.
