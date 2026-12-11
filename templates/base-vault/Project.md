---
name: "{{project_name}}"
prefix: "{{prefix}}"
startAt: {{start_at}}
locale: "{{locale}}"
domain: general
---

# {{project_name}} · Project Setup & Rules

This file is the single source of truth for how humans and AI agents collaborate in this vault.
Edit the YAML schema below to add custom types, folders, statuses, or wiki layers — then run `obpm sync`.

## Schema

```yaml
paths:
  wiki: wiki
  inbox: Inbox
  templates: Templates
  boards: Boards
  stateDir: .pm
  homeFile: wiki/Home.md
  mapFile: Projects.md
  logFile: wiki/Log.md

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

wikiTypes:
  area:
    label: Knowledge Areas
    folder: wiki
    level: 3
    icon: "📚"
    callout: info
    triggers: [plan-sync, git-drift, adr-change]
    contextSources: [plans, git-diff, tickets, adrs, inbox]
    embedBoard: Boards/Linked.base
    defaultLayout:
      - { block: hero, purpose: "2-sentence overview of this area" }
      - { heading: "Current State", block: prose, from: [plans, tickets] }
      - { heading: "Key Rules & Constraints", block: callout-important, from: [adrs] }
  code:
    label: "1. Code & Mechanisms"
    folder: wiki/code
    level: 1
    icon: "💻"
    callout: tip
    triggers: [git-drift, ticket-sync, adr-change]
    contextSources: [git-diff, tickets, adrs, inbox]
    embedBoard: Boards/Linked.base
    defaultLayout:
      - { block: hero, purpose: "Mechanism and responsibility in 2 sentences" }
      - { heading: "Mechanism & Flow", block: mermaid, from: [git-diff, tickets] }
      - { heading: "Technical Components & Files", block: table, from: [git-diff, tickets] }
      - { heading: "Invariants & Edge Cases", block: callout-important, from: [adrs, tickets] }
  architecture:
    label: "2. Architecture"
    folder: wiki/architecture
    level: 2
    graphRole: hub
    icon: "🏛️"
    callout: note
    triggers: [child-update, ticket-sync, adr-change]
    contextSources: [child-facts, tickets, adrs]
    embedBoard: Boards/Linked.base
    defaultLayout:
      - { block: hero, purpose: "System boundaries and verified architectural state" }
      - { heading: "System Topology & Data Flow", block: mermaid, from: [child-facts, adrs] }
      - { heading: "Component Interaction & Code Links", block: table, from: [child-facts, tickets] }
      - { heading: "Architectural Invariants", block: callout-important, from: [adrs] }
  module:
    label: "3. Modules"
    folder: wiki/modules
    level: 3
    icon: "🧩"
    callout: info
    triggers: [plan-sync, adr-change]
    contextSources: [plans, child-facts, adrs]
    embedBoard: Boards/Linked.base
    defaultLayout:
      - { block: hero, purpose: "Technical product subsystem and responsibility" }
      - { heading: "Technical Parts & Interfaces", block: table, from: [plans, child-facts] }
      - { heading: "Module Flow", block: mermaid, from: [plans] }
```

## Project Context

*Describe the goal, scope, and key stakeholders of {{project_name}} here.*

## Agent Rules & Human Gates

1. **Load context & task briefings first:** Run `obpm context --format markdown` at session startup, and run `obpm brief <KEY> --format markdown` before implementing or planning a specific item.
2. **Use `obpm` for all PM & Wiki mutations** (`new`, `update`, `start`, `complete`, `supersede`, `wiki`, `sync`) so locks, sequential IDs, `stage` shadow fields, rollups, and `wiki/Log.md` stay consistent.
3. **Gate 1 (Plan approval):** Do not execute items under a container while it is in `unstarted` (`draft`). Wait for human approval (`ready`).
4. **Gate 2 (Review & acceptance):** When all child items finish, the parent container rolls up to `review` (`in-review`) for human acceptance. Never move a container to `completed` without explicit human confirmation.
5. **Karpathy Many-to-Many Wiki Management:** Run `obpm wiki delta --format markdown` to view the full wiki index alongside open deltas. Do not create 1 page per ticket: `obpm wiki ack --from-ticket <KEY>` trivial tickets, merge related deltas into existing pages via `obpm wiki context <page>` -> `obpm wiki apply <page>`, and create new pages only for genuinely standalone mechanisms or subsystems. Every change is recorded in `wiki/Log.md`.
6. **Hard boundaries / taboos:**
   - Do not send external communications, sign commitments, or publish irreversible changes without explicit human approval.
