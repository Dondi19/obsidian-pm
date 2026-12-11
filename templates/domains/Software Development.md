---
name: "Software Project"
prefix: "APP"
startAt: 1
locale: "en"
domain: software-development
description: "Project department (Cockpit, Project->Goal Map, Project Cards, Goal Rollups) paired with a 5-layer Karpathy Project Wiki (1. Code -> 2. Architecture -> 3. Modules -> 4. Features -> 5. Product) + ADRs & central Wiki Log."
---

# {{project_name}} · Software Development Setup & Rules

This file configures a Plan-First software project management & 5-layer Karpathy Project Brain workflow.
Edit any type, status, folder, layout, or rule below and run `obpm sync` to apply changes.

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
  release:
    role: container
    folder: releases
    icon: "🎯"
    gate1: false
    rollup: true
    wikiSync: true
    template: Release.md
    embedBoard: Boards/Linked.base
    statuses:
      planned: unstarted
      active: active
      ready-to-ship: review
      shipped: terminal
      archived: terminal

  project:
    role: container
    folder: projects
    icon: "📁"
    gate1: true
    rollup: true
    wikiSync: true
    template: Project.md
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
    wikiSync: true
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
  requireAreasFor: []
  requireParentFor: []

wikiTypes:
  code:
    label: "1. Code & Mechanisms"
    folder: wiki/code
    level: 1
    graphRole: leaf
    icon: "💻"
    callout: tip
    triggers: [git-drift, ticket-sync, adr-change]
    contextSources: [git-diff, tickets, adrs, inbox]
    styleHint: "Karpathy building block: concrete technical mechanism, key files, parameters, and invariants. No user-marketing prose."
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
    styleHint: "Verified system picture: Mermaid diagrams (linked to [[wiki/code/...]] entries) and clear explanation of the current state."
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
    graphRole: leaf
    icon: "🧩"
    callout: info
    triggers: [plan-sync, adr-change]
    contextSources: [plans, child-facts, adrs]
    styleHint: "Technical product subsystem: responsibility, interfaces, backing code mechanisms, and completed plans."
    embedBoard: Boards/Linked.base
    defaultLayout:
      - { block: hero, purpose: "Technical product part and responsibility" }
      - { heading: "Technical Parts & Interfaces", block: table, from: [plans, child-facts] }
      - { heading: "Module Flow", block: mermaid, from: [plans] }
      - { heading: "Rules & Boundaries", block: callout-important, from: [adrs, plans] }

  feature:
    label: "4. Features & Roadmap"
    folder: wiki
    singletonFile: wiki/Features.md
    level: 4
    graphRole: singleton
    icon: "✨"
    callout: example
    triggers: [project-sync]
    contextSources: [projects, module-summaries]
    styleHint: "Functional roadmap driven by projects: capabilities that already exist today and capabilities coming through active/planned projects."
    embedBoard: Boards/Projects.base
    defaultLayout:
      - { block: hero, purpose: "Functional evolution of the product (Current + Upcoming)" }
      - { heading: "Capability Roadmap", block: mermaid, from: [projects] }
      - { heading: "Available Today & Upcoming via Projects", block: table, from: [projects, module-summaries] }

  product:
    label: "5. Product"
    folder: wiki
    singletonFile: wiki/Product.md
    level: 5
    graphRole: singleton
    icon: "📦"
    callout: success
    triggers: [release-sync, adr-change]
    contextSources: [releases, projects, adrs]
    styleHint: "Pure shipped product truth from achieved Goals/Releases: everything the product verifiably already does today."
    embedBoard: null
    defaultLayout:
      - { block: hero, purpose: "What the product is and verifiably does today" }
      - { heading: "Core Capabilities", block: wiki-grid, from: [releases, projects] }
      - { heading: "Shipped Scope by Milestone", block: table, from: [releases] }
      - { heading: "Product Principles", block: callout-important, from: [adrs] }
```

## Project Context

*Summarize the software product, target users, architecture highlights, and linked repository here.*

## Agent Rules & Human Gates

1. **Always start with `obpm context --format markdown`** for vault overview, and run **`obpm brief <KEY> --format markdown`** before starting a specific ticket, plan, or project.
2. **Project Department (`Start.md` & `Projects.md`):**
   - **Releases (`releases/`)** are overarching **Goals / Milestones** fulfilled when their linked `projects` reach 100 % (`planned -> active -> ready-to-ship -> shipped`).
   - **Project Cards (`projects/`)** hold a crisp Project Summary and embed all linked Feature Plans (`plans/features/`, read-only *What & Why* for coding agents) and Tech-Specs (`plans/dev/`, technical *How*).
3. **Gate 1 (No code before approval):** Never write production code while the Feature Plan, Tech-Spec, or Project is in `draft` (`unstarted`).
4. **Atomic execution & Cascading Gate 2:**
   - Use `obpm start <KEY>` and `obpm complete <KEY> --artifact <commit-sha>` (`--require-gate2` for high-risk changes).
   - Completion rolls up automatically: `Ticket -> Tech-Spec -> Feature Plan (Gate 2) -> Project (Gate 2) -> Release / Goal (ready-to-ship)`.
5. **5-Layer Karpathy Wiki Management (Many-to-Many via `obpm wiki delta`):**
   - Run `obpm wiki delta --format markdown` to inspect the full 5-layer wiki index alongside unprocessed commits, tickets, plans, projects, and goals.
   - **Do not create 1 page/module per ticket:** `obpm wiki ack --from-ticket <KEY> --reason "..."` trivial tickets; merge related tickets/commits into existing `wiki/code/*` mechanisms; cascade verified mechanisms into `wiki/architecture/*`; update `wiki/modules/*` from completed plans; update `wiki/Features.md` from projects; and update `wiki/Product.md` when a Release/Goal ships.
   - To customize a page's Baustein blueprint without polluting Obsidian Properties, add an invisible `<!-- OBPM:LAYOUT ... -->` YAML comment below its frontmatter. Every wiki & ADR action is logged in `wiki/Log.md`.
6. **Hard boundaries:** Never deploy to production, alter credentials/permissions, or push to external remotes without explicit human confirmation.
