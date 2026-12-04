# Obsidian PM (`obpm`)

A schema-driven **Obsidian Project Management & Project Brain** CLI and minimal vault template for human-AI collaboration across **any domain** (software engineering, real estate, content, operations, research).

## Core Principles

1. **Minimal Base-Vault:** Starts ultra-clean with only `Start.md`, `Project.md`, `AGENTS.md`, `Inbox/`, `wiki/`, `plans/`, `tracker/`, 4 schema-agnostic `.base` boards, 3 templates, and optional `pm-cockpit.css` (**zero community plugins required**).
2. **Project DNA in One File (`Project.md`):** Flat YAML frontmatter + a fenced `yaml` schema block + prose rules for humans & AI agents. Domain templates (like `templates/domains/Software Development.md`) are plain `.md` files — zero hardcoding in the CLI.
3. **5 Semantic Stages (`unstarted | ready | active | review | terminal`):** Users can name types, folders, and statuses however they want; `obpm` mirrors `role` and `stage` into frontmatter so Obsidian `.base` boards, `ready`, cascading progress rollups, Gate 1/2, and `doctor` work automatically for every custom workflow.
4. **Single-Call Agent Briefing (`obpm context --format markdown`):** Any AI agent joining a vault immediately knows what the project is about, its schema, its rules/gates, and what is ready or waiting on human input.

## Install Globally

```sh
git clone https://github.com/Dondi19/obsidian-pm.git
cd obsidian-pm
uv tool install -e .
obpm install-skills --host all
```

## Quickstart

```sh
# 1. Start minimal (any project)
obpm init ~/Documents/Obsidian/MyProject --name "My Project" --prefix MYP --locale en

# 2. Or start with a domain .md template (and link a code repo)
obpm init ~/Documents/Obsidian/MyApp --name "My App" --prefix APP --locale de --domain "Software Development" --repo ~/Projects/MyApp

# 3. Inspect context as an AI agent
obpm context --format markdown

# 4. Create & manage work
obpm new plan "Launch v1" --priority high
obpm status launch-v1 ready
obpm new task "Draft landing page" --parent launch-v1 --status to-do
obpm ready
obpm complete MYP.1 --artifact "https://example.com/draft"
obpm doctor --fix
```
