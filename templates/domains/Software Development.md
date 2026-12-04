---
name: "Software Project"
prefix: "APP"
startAt: 1
locale: "en"
domain: software-development
description: "Product & engineering workflow with Releases, Projects, Feature Plans, Tech-Specs, Tickets (task/bug/chore/spike/idea), ADRs, and Gate 1 / Feature-Level Gate 2."
---

# {{project_name}} · Software Development Setup & Rules

This file configures a full Plan-First software product & engineering workflow.
Edit any type, status, folder, or rule below and run `obpm sync` to apply changes.

## Schema

```yaml
paths:
  wiki: wiki
  inbox: Inbox
  templates: Templates
  boards: Boards
  stateDir: .pm
  homeFile: wiki/Home.md
  mapFile: wiki/Project-Map.md

types:
  release:
    role: container
    folder: releases
    icon: "🚀"
    gate1: false
    rollup: false
    embedBoard: Boards/Linked.base
    statuses:
      planned: unstarted
      active: active
      shipped: terminal
      archived: terminal

  project:
    role: container
    folder: projects
    icon: "📁"
    gate1: true
    rollup: true
    wikiSync: true
    embedBoard: Boards/Linked.base
    extraFields: [release]
    statuses:
      draft: unstarted
      planned: ready
      active: active
      blocked: active
      in-review: review
      completed: terminal
      cancelled: terminal

  feature:
    role: container
    folder: plans/features
    icon: "🧩"
    gate1: true
    rollup: true
    wikiSync: true
    template: Plan.md
    embedBoard: Boards/Linked.base
    extraFields: [project, release]
    levelAliases: [feature, product]
    statuses:
      draft: unstarted
      ready-for-development: ready
      in-development: active
      blocked: active
      in-review: review
      completed: terminal
      rejected: terminal

  tech-spec:
    role: container
    folder: plans/dev
    icon: "📐"
    gate1: true
    rollup: true
    autoCompleteWithParent: true
    embedBoard: Boards/Linked.base
    extraFields: [project, release]
    levelAliases: [tech-spec, implementation]
    statuses:
      draft: unstarted
      ready-for-development: ready
      in-development: active
      blocked: active
      in-review: review
      completed: terminal
      rejected: terminal

  task:
    role: item
    folder: tracker
    numbered: true
    icon: "☑️"
    template: Task.md
    extraFields: [fileOwnership, verificationProfiles, requireGate2, landedCommit]
    statuses:
      backlog: unstarted
      to-do: ready
      in-progress: active
      blocked: active
      in-review: review
      done: terminal
      cancelled: terminal

  bug:
    role: item
    folder: tracker
    numbered: true
    icon: "🐛"
    template: Task.md
    defaultStatus: open
    extraFields: [fileOwnership, verificationProfiles, requireGate2, landedCommit]
    statuses:
      backlog: unstarted
      open: ready
      to-do: ready
      in-progress: active
      blocked: active
      in-review: review
      done: terminal
      cancelled: terminal

  chore:
    role: item
    folder: tracker
    numbered: true
    icon: "🔧"
    template: Task.md
    extraFields: [fileOwnership, verificationProfiles, requireGate2, landedCommit]
    statuses:
      backlog: unstarted
      to-do: ready
      in-progress: active
      blocked: active
      in-review: review
      done: terminal
      cancelled: terminal

  spike:
    role: item
    folder: tracker
    numbered: true
    icon: "🔬"
    template: Task.md
    statuses:
      backlog: unstarted
      to-do: ready
      in-progress: active
      blocked: active
      in-review: review
      done: terminal
      cancelled: terminal

  idea:
    role: item
    folder: tracker
    numbered: true
    icon: "💡"
    template: Task.md
    statuses:
      backlog: unstarted
      to-do: ready
      in-progress: active
      in-review: review
      done: terminal
      cancelled: terminal

  decision:
    role: decision
    folder: wiki/decisions
    icon: "⚖️"
    template: Decision.md
    statuses:
      proposed: review
      accepted: terminal
      superseded: terminal

doctor:
  checkBrokenLinks: true
  checkInbox: true
  requireAreasFor: [feature]
  requireParentFor: []
```

## Project Context

*Summarize the software product, target users, architecture highlights, and linked repository here.*

## Agent Rules & Human Gates

1. **Always start with `obpm context --format markdown`** to load the active schema, wiki areas, live work, and rules.
2. **Feature Plans vs. Tech-Specs:**
   - **Feature Plans (`plans/features/`):** Strictly **read-only for coding agents** — contain only the *What & Why*, UX/user flows, and customer acceptance criteria. Never write code paths or SQL schemas into a Feature Plan.
   - **Tech-Specs (`plans/dev/`):** Technical backside linked via `--parent <feature>` (or standalone under a `project` for pure infra/ops).
3. **Gate 1 (No code before approval):** Never write production code while the Feature Plan or Tech-Spec is in `draft` (`unstarted`). Wait for human approval (`ready-for-development`).
4. **Atomic execution & Gate 2:**
   - Update status & phase via `obpm status <KEY> in-progress` and `obpm phase <KEY> implementing`, then `validating` during QA/review.
   - Use `obpm complete <KEY> --artifact <commit-sha>` on landing (add `--require-gate2` for high-risk changes such as DB migrations, auth/permissions, or deployment/harness edits).
   - Standard tickets auto-complete and roll up: Tech-Spec auto-completes at 100 % when paired with a Feature Plan, and the Feature Plan moves to `in-review` for human **Feature-Level Gate 2**.
5. **Self-maintaining Wiki:** Whenever a Feature Plan completes, check `obpm wiki-queue`, update the linked `wiki/` area pages in concise prose, and mark `obpm wiki-sync <ID> synced`.
6. **Hard boundaries:** Never deploy to production, alter credentials/permissions, or push to external remotes without explicit human confirmation.
