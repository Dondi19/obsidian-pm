---
name: obsidian-pm
description: Schema-driven Obsidian Project Management & 5-layer Karpathy Project Brain workflow using the global `obpm` CLI. Use when managing any project vault (reading context/briefings, creating/updating releases/goals, projects, plans, tasks, ADRs, running Karpathy wiki delta/context/apply/ack/lint, adapting Project.md schemas) OR when setting up a brand-new project vault via the interactive onboarding interview.
---

# Obsidian PM & 5-Layer Karpathy Project Brain (`obpm`)

This skill powers human-AI collaboration using an Obsidian vault split into two clean halves enforced by `Project.md` and **`obpm`**:
1. **Project Department (`Start.md` & `Projects.md` / `Projekte.md`):** Daily cockpit, strategic `Projects ──► Goals/Releases` Mermaid diagram, Project Cards with summaries + linked plans, and Releases as true Goals/Milestones (`rollup: true`).
2. **5-Layer Karpathy Project Wiki (`wiki/`):**
   - **1. `code` (`wiki/code/*`):** Karpathy building blocks & technical mechanisms (driven by Git commits + tickets)
   - **2. `architecture` (`wiki/architecture/*`):** System Mermaid diagrams (linked to `code/*`) & verified current state
   - **3. `module` (`wiki/modules/*`):** Technical parts/subsystems of the product (driven by completed plans)
   - **4. `feature` (`wiki/Features.md` singleton):** Functional roadmap — capabilities available today + upcoming via projects
   - **5. `product` (`wiki/Product.md` / `wiki/Produkt.md` singleton):** Pure shipped product truth from achieved Goals/Releases
   - **Cross-cutting:** `wiki/decisions/*` (bitemporal ADRs) & **`wiki/Log.md`** (central audit trail of all wiki & ADR changes)

---

## Mode 1: Working Inside an Existing Project Vault

### 1. Always Load Context & Task Briefing First
```sh
obpm context --format markdown
obpm brief <KEY> --format markdown   # Before starting a specific ticket, plan, project, or release!
```
*(Pass `--vault <path>` if outside the vault without a `.obpm-vault` pointer.)*

### 2. Core PM & Wiki Commands (Never Hand-Edit Frontmatter Counters or Rollups)
- **Inspect:** `obpm schema`, `obpm list [--type T] [--stage S] [--area A]`, `obpm get <KEY>`, `obpm ready`, `obpm brief <KEY> --format markdown`
- **Create:** `obpm new <type> "<title>" [--parent P] [--area A] [--depends-on D] [--priority P] [--status S] [--field release=<GOAL>] [--body-file F]`
- **Agent Lifecycle Hooks:**
  - Start work: `obpm start <KEY> [--session "<host>:<id>"]`
  - Enter QA/review: `obpm phase <KEY> validating`
  - Complete / land: `obpm complete <KEY> [--artifact <commit-or-link>] [--require-gate2]` *(cascades `Ticket -> Plan -> Project -> Goal/Release` & refreshes `Start.md` / `Projects.md`)*
- **Bitemporal ADRs (Logged automatically in `wiki/Log.md`):**
  - `obpm new decision "<title>" --status accepted [--supersedes <OLD_KEY>] --area "<Page>"`
  - `obpm supersede <OLD_KEY> <NEW_KEY>`
- **Karpathy Many-to-Many Wiki Management (Never 1 Page/Module per Ticket!):**
  - **Step 1 — Inspect Full Index & Deltas:** `obpm wiki delta --format markdown` *(shows top-down 5-layer index + all unsynced tickets, completed plans/projects/goals, code drift, and Inbox notes)*
  - **Step 2a — Skip / Acknowledge Trivial Deltas:** `obpm wiki ack [page] --from-ticket <KEY> --reason "Trivial fix, no mechanism change"` *(clears drift/`needsReview` or marks ticket `not-needed` and logs in `wiki/Log.md`)*
  - **Step 2b — Merge into Existing Page (Default ~80%):**
    1. `obpm wiki context "<Page-or-Plan>" --format markdown` *(delivers layer-specific data, `OBPM:LAYOUT` / `defaultLayout` blueprint, and CSS Baustein syntax)*
    2. `obpm wiki apply "<Page>" --facts-file <file> [--section "<Heading>"] [--from-ticket K1 --from-ticket K2] [--from-plan P1] --reason "..."` *(link/shrink safety brakes, preserves `HUMAN-NOTES`, flags `architecture` hubs, writes `wiki/Log.md`)*
  - **Step 2c — Create / Split Only for Standalone Mechanisms or Subsystems:** `obpm wiki new <code|architecture|module> "<Title>" --summary "..." [--code-path "src/**"] [--parent-concept "<Arch>"]`
  - **Page Blueprint & Graph Hygiene:** `obpm wiki layout "<Page>"` *(customize per page via invisible `<!-- OBPM:LAYOUT ... -->` YAML comment below frontmatter — never put nested layout objects in YAML frontmatter)*, `obpm wiki lint`, `obpm wiki status`, `obpm wiki install-hook`
- **Structure & Health:** `obpm sync`, `obpm doctor`, `obpm doctor --fix`

### 3. Universal Human-AI Invariants
1. **Follow `Project.md` rules first.**
2. **Gate 1 (`unstarted`):** Never execute items under a `gate1: true` container while it is still `unstarted` (`draft`).
3. **Gate 2 (`review`):** Containers rolling up to `review` (`in-review` / `ready-to-ship`) wait for explicit human acceptance before moving to `terminal`.

---

## Mode 2: Setting Up a New Project Vault (Interactive 5-Question Onboarding)

Run a fast 2-round interview whenever the user asks to set up a new project vault:
1. **Round 1 (Open Pitch):** Ask about project goal, scope, language (`de`/`en`), target folder, and optional linked Git repository.
2. **Round 2 (Tailored Proposals for Questions 2–5):** Check `obpm domains` and propose concrete defaults for work structure (`Base-Vault` vs. `Software Development`), initial architecture/module pages, Gate 1/2 taboos, and initial projects/goals/plans.
3. **Execution (After Go):** Run `obpm init "<vault>" --name "<name>" --prefix "<PFX>" --locale "<de|en>" [--domain "Software Development"] [--repo "<repo>"]`, tailor `Project.md`, seed initial `wiki/` pages and plans/projects via `obpm`, and verify `obpm doctor --fix` (`healthy: true`).

---

## Mode 3: Vault Cleanup & Hygiene Routine (Read-Only First)

Trigger **only** when the user explicitly asks to audit or clean up vault/wiki hygiene:
1. Run `obpm doctor` and `obpm wiki lint` (read-only).
2. Run `obpm doctor --fix` for safe deterministic repairs (missing folders/singletons, shadow fields, rollups, `Projects.md` & `Home.md` views).
3. Present any items requiring human judgment (`strayRootItems`, `untitledFiles`, `invalidNotes`, `orphanPages`, `oversizedPages`, `inboxNotes`, open `wiki delta` items) and wait for confirmation before mutating.
