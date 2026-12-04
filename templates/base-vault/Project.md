---
name: "{{project_name}}"
prefix: "{{prefix}}"
startAt: {{start_at}}
locale: "{{locale}}"
domain: general
---

# {{project_name}} · Project Setup & Rules

This file is the single source of truth for how humans and AI agents collaborate in this vault.
Edit the YAML schema below to add custom types, folders, statuses, or fields — then run `obpm sync`.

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
  plan:
    role: container
    folder: plans
    icon: "🧩"
    gate1: true
    rollup: true
    wikiSync: true
    template: Plan.md
    embedBoard: Boards/Linked.base
    statuses:
      draft: unstarted
      ready: ready
      in-progress: active
      blocked: active
      in-review: review
      completed: terminal
      cancelled: terminal

  task:
    role: item
    folder: tracker
    numbered: true
    icon: "☑️"
    template: Task.md
    statuses:
      backlog: unstarted
      to-do: ready
      in-progress: active
      blocked: active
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
  requireAreasFor: []
  requireParentFor: []
```

## Project Context

*Describe the goal, scope, and key stakeholders of {{project_name}} here.*

## Agent Rules & Human Gates

1. **Always start with `obpm context --format markdown`** to load this project's schema, rules, wiki areas, and current work state.
2. **Use `obpm` for all PM mutations** (`new`, `update`, `status`, `complete`, `wiki-sync`, `sync`) so locks, sequential IDs, `stage` shadow fields, and progress rollups stay consistent.
3. **Gate 1 (Plan approval):** Do not execute items under a plan while the plan is in `unstarted` (`draft`). Wait for human approval (`ready`).
4. **Gate 2 (Review & acceptance):** When all child items finish, the parent plan automatically rolls up to `review` (`in-review`) for human acceptance. Never move a plan to `completed` without explicit human confirmation.
5. **Durable Wiki vs. Temporary Work:** Keep durable knowledge in `wiki/` and update linked wiki area pages when completed plans show up in `obpm wiki-queue`.
6. **Hard boundaries / taboos:**
   - Do not send external communications, sign commitments, or publish irreversible changes without explicit human approval.
