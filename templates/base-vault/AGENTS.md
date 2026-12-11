# Agent Instructions ({{project_name}})

This directory is an **Obsidian PM & Project Brain** vault managed by the global `obpm` CLI.

## Mandatory Protocol

1. **Load context first:** Run `obpm context --format markdown` at session start, and `obpm brief <KEY> --format markdown` before working on a specific ticket, plan, or project.
2. **Use `obpm` for PM & Wiki mutations:** Never hand-edit frontmatter counters, `stage`, `role`, or `progress` manually — use `obpm new`, `obpm update`, `obpm start`, `obpm complete`, `obpm supersede`, `obpm wiki delta|context|apply|ack|lint`, and `obpm sync`.
3. **Respect human gates & project rules:** Follow the **Agent Rules & Human Gates** section in `Project.md` without exception.
4. **Keep the vault healthy:** Run `obpm doctor` and `obpm wiki lint` to verify links, rollups, and wiki graph hygiene.
