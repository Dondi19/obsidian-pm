---
name: obsidian-pm
description: Schema-driven Obsidian Project Management & Project Brain workflow using the global `obpm` CLI. Use when managing any project vault (reading context, creating/updating plans, tasks, decisions, running rollups/doctor/wiki-sync, adapting Project.md schemas) OR when setting up a brand-new project vault via the interactive 5-question onboarding interview.
---

# Obsidian PM & Project Brain (`obpm`)

This skill enables human-AI collaboration on **any kind of project** (software, real estate, marketing, research, operations, personal) using an Obsidian vault whose structure and rules live in `Project.md` and are enforced by the global **`obpm`** CLI.

---

## Mode 1: Working Inside an Existing Project Vault

### 1. Always Load Context First
At the start of any PM task (or when joining a project), run:

```sh
obpm context --format markdown
```

*(Pass `--vault <path>` if you are outside the vault and there is no `.obpm-vault` pointer in the current repository.)*

This single call gives you:
- The vault's exact **configured types, folders, allowed statuses, stage mappings, and custom fields**
- All durable **Wiki Areas**
- The **Project Context & Agent Rules** from `Project.md`
- The live snapshot (**Waiting on Human**, **Ready Items**, **Active Work**, **Wiki-Sync Pending**)

### 2. Core Commands (Always Use `obpm` Instead of Hand-Editing Frontmatter)
- **Inspect:** `obpm schema`, `obpm list [--type T] [--stage S] [--area A] [--field k=v]`, `obpm get <KEY>`, `obpm ready`, `obpm wiki-queue`
- **Create:** `obpm new <type> "<title>" [--parent P] [--area A] [--depends-on D] [--priority P] [--status S] [--field k=v] [--body-file F | --body-stdin]`
- **Agent Lifecycle Hooks:**
  - Start work (1 call): `obpm start <KEY> [--session "<host>:<id>"]` *(sets first `active` status + `agentPhase: implementing` + links session)*
  - Enter QA/review: `obpm phase <KEY> validating`
  - Complete / land: `obpm complete <KEY> [--artifact <commit-or-link>] [--require-gate2]` *(rolls up ancestors & refreshes KPI/Mermaid views)*
- **Update:** `obpm status <KEY> <status>`, `obpm comment <KEY> "..."`, `obpm link-session <KEY> "<host>:<id>"`, `obpm update <KEY> [--field k=v] [--parent P] [--area A] ...`
- **Wiki Sync:** Update the target wiki area page(s) in concise prose, then run `obpm wiki-sync <ID> synced`
- **Structure & Health:** `obpm sync` (after editing `Project.md`), `obpm doctor` (read-only audit), `obpm doctor --fix` (safe deterministic repairs: missing folders, shadow `role`/`stage` fields, rollups, KPI/Mermaid views)

### 3. Universal Human-AI Invariants
1. **Follow `Project.md` rules first:** Every project can define its own domain rules, taboos, and gates inside `Project.md`.
2. **Gate 1 (`unstarted`):** Do not execute items under a `gate1: true` container while the container is still `unstarted` (e.g. `draft`).
3. **Gate 2 (`review`):** Containers rolling up to `review` (or high-risk items with `requireGate2: true`) wait for explicit human acceptance before moving to `terminal`.
4. **Customizing a running project:** When the user asks to add a type, status, folder, or custom field (e.g. *"add status `permit-review` before `done`"* or *"add field `budget`"*), edit the YAML block in `Project.md` and immediately run `obpm sync && obpm doctor`.

---

## Mode 2: Setting Up a New Project Vault (Interactive 5-Question Onboarding)

Trigger this flow whenever the user asks to create or set up a new project vault (e.g., *"set up a new Obsidian PM vault for X"*, *"richte mir ein neues Projekt-Vault ein"*).

Run a **fast 2-round interview** so the user never faces a cold 20-question form:

### Round 1 — Question 1 (Open Pitch)
Ask **Question 1** first (in the user's language):
1. **Goal, Scope & Frame:** *"What is this project about, what is the main goal, which language should the vault use (`de`/`en`), where should the vault folder live — and is there a linked code repository?"*

### Round 2 — Tailored Proposals for Questions 2–5
Using the user's answer from Round 1, check `obpm domains` for matching built-in domain templates and present **concrete, tailored defaults** for Questions 2–5 in one compact message (so the user can simply approve or tweak):

2. **Work Structure & Status Flow:** Propose either the minimal Base-Vault (`plan` + `task` + `decision`), a matching domain `.md` (e.g., `Software Development.md`), or custom container/item types & statuses mapped to the 5 semantic stages (`unstarted | ready | active | review | terminal`).
3. **Durable Knowledge Areas (Wiki Pillars):** Propose 3–6 domain-specific wiki area pages (with fitting emojis/icons) that describe the lasting state of the project.
4. **Human-AI Boundaries (Gates & Taboos):** Propose clear Gate 1 / Gate 2 boundaries and domain-specific taboos (e.g., no external emails/contracts/deploys/budget commitments without human sign-off).
5. **Custom Fields & First Live Content:** Suggest useful custom fields (e.g., `budget`, `deadline`, `owner`, or `fileOwnership`) and ask if the user already has 1–3 initial plans, open decisions, or tasks to populate the cockpit immediately.

### Execution (After User Confirms)
Once the user gives the Go:
1. Run `obpm init "<vault_path>" --name "<name>" --prefix "<PREFIX>" --locale "<de|en>" [--domain "<domain>"] [--repo "<repo_path>"]`.
2. Tailor `Project.md` with the agreed YAML schema (types, folders, statuses, extra fields, doctor rules), **Project Context**, and **Agent Rules & Human Gates**.
3. Create the agreed `wiki/<Area>.md` pages (each with `icon: <emoji>` in frontmatter and `![[Boards/Linked.base]]` embedded at the bottom) and link them cleanly on `wiki/Home.md`.
4. Run `obpm sync` so all custom folders exist.
5. Create any initial plans, decisions, or tasks via `obpm new`.
6. Run `obpm doctor --fix` and verify `healthy: true`, then give the user a concise summary of the ready-to-open Obsidian vault.

---

## Mode 3: Vault Cleanup & Hygiene Routine (Read-Only First)

Trigger this routine **only** when the user explicitly asks to audit, clean up, or check vault/wiki hygiene (never unprompted during normal feature/task work):

1. **Read-Only Audit First:**
   ```sh
   obpm doctor
   ```
   Inspects broken wikilinks, `strayRootItems` (unexpected files/folders in the vault root), `untitledFiles` (`Untitled*` / `Unbenannt*`), `invalidNotes` (missing/unknown `type` or invalid `status`), rollup drift, outdated auto-views, `Inbox/` notes, `orphans`, stale `activeInProgress`, `wikiSyncPending`, and `archiveCandidates`.
2. **Safe Deterministic Auto-Fix:**
   ```sh
   obpm doctor --fix
   ```
   Automatically creates missing schema folders, syncs `role`/`stage` shadow fields, recalculates all container `progress` rollups, and refreshes KPI/Mermaid auto-views — without deleting or rewriting any human prose.
3. **Human-Gated Triage (Ask Before Mutating):**
   Present a short, grouped list of items needing human judgment and **wait for explicit confirmation** before changing them:
   - `strayRootItems` & `untitledFiles` → move into the proper folder (`wiki/`, `Inbox/`, `Attachments/`) or delete
   - `invalidNotes` → repair frontmatter `type`/`status` via `obpm update`
   - `inboxNotes` → convert into structured plans/tasks/decisions via `obpm new` or discard
   - `wikiSyncPending` → update the linked `wiki/` area page(s) in concise prose, then mark `obpm wiki-sync <ID> synced`
   - `archiveCandidates` & stale `activeInProgress` → archive completed items via `obpm archive <KEY>` or reset/close stale items

