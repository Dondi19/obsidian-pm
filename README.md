# Obsidian PM (`obpm`)

A schema-driven **Obsidian Project Management & 5-Layer Karpathy Project Brain** CLI and vault template for human-AI collaboration (**zero community plugins required**).

## Architecture

1. **Project Department (`Start.md` & `Projects.md` / `Projekte.md`):**
   - **Cockpit (`Start.md`):** Daily control room for Gate 1 approvals, Gate 2 acceptances, decisions, active work, and wiki status.
   - **Projects & Goals (`Projects.md` / `Projekte.md`):** Auto-rendered `Projects ──► Goals/Releases` Mermaid map + live Project Cards (`Project Summary` + embedded plans) + Releases as true Milestones (`rollup: true`).
2. **5-Layer Karpathy Project Wiki (`wiki/`):**
   - **1. `code` (`wiki/code/*`):** Atomic technical mechanisms & building blocks (driven by Git commits + tickets)
   - **2. `architecture` (`wiki/architecture/*`):** System Mermaid diagrams (linked to `code/*`) & verified current state
   - **3. `module` (`wiki/modules/*`):** Technical product subsystems (driven by completed plans)
   - **4. `feature` (`wiki/Features.md`):** Functional roadmap — available today + upcoming via projects
   - **5. `product` (`wiki/Product.md` / `wiki/Produkt.md`):** Shipped product capabilities from achieved Goals/Releases
   - **Cross-cutting:** `wiki/decisions/*` (bitemporal ADRs) + **`wiki/Log.md`** (central chronological change log)
3. **Many-to-Many Karpathy Curation & Two-Way Context:**
   - `obpm wiki delta --format markdown` presents the full 5-layer wiki index alongside unprocessed tickets, commits, plans, projects, and goals (`ack` trivial tickets, `apply` merges into existing pages, `new` only for standalone mechanisms, `lint` for graph hygiene).
   - `obpm brief <KEY> --format markdown` feeds the matching wiki altitude, parent chain, and active ADRs back into agent execution.
   - 2-tier Baustein blueprints (`wikiType.defaultLayout` in `Project.md` + optional invisible `<!-- OBPM:LAYOUT ... -->` per page) keep Obsidian Properties 100% clean.

## Install Globally

```sh
git clone https://github.com/Dondi19/obsidian-pm.git
cd obsidian-pm
uv tool install -e .
obpm install-skills --host all --force
```

## Quickstart

```sh
# Initialize a Software PM + 5-Layer Wiki vault linked to a Git repository
obpm init ~/Documents/Obsidian/MyApp --name "My App" --prefix APP --locale de --domain "Software Development" --repo ~/Projects/MyApp

# Inspect global context, task-scoped briefing, and Karpathy wiki deltas
obpm context --format markdown
obpm brief APP.1 --format markdown
obpm wiki delta --format markdown
obpm wiki lint
obpm doctor --fix
```
