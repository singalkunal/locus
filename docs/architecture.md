# Locus architecture

Locus is a local-first context and memory system for one person on one Mac. Ambient memory quietly remembers useful, eligible context in the background as the user works, without requiring everything to be saved manually. Spatial memory lets the user point to present or historical objects, recall source-backed context, and share a small approved package with any connected agent.

The system is split into five layers so capture, memory, privacy, packaging, and agent connections can change independently.

```mermaid
flowchart LR
    Mac[Native Mac shell\ncapture + pointing + review]
    Memory[Local memory data plane\njournal + evidence + recall]
    Control[Control and privacy plane\npolicy + approval + deletion]
    Context[Bounded agent context\nselection + sources + receipt]
    Adapters[Replaceable agent adapters\nCodex · Claude Code · Cursor · Hermes]

    Mac --> Memory
    Mac --> Control
    Memory --> Control
    Control --> Context
    Context --> Adapters
    Adapters -->|proposal or answer| Mac
```

## 1. Native Mac capture and spatial shell

The native Mac layer owns the parts that require macOS: screen and workspace awareness, Accessibility signals, drawing and selection, anchored interface elements, and the trusted sharing confirmation.

Ambient capture is adaptive rather than a continuous video recording. Locus watches eligible workspace changes and takes bounded visual checkpoints when the screen meaningfully changes. It removes mechanical duplicates and slows down when little is happening. Raw keystrokes are never recorded. Microphone and system audio are separate explicit modes, not implied by screen memory.

Privacy starts before storage. The capture layer builds an allowlist of eligible sources before screen content is delivered. Excluded apps, windows, profiles, sites, lock screens, and Locus itself are rejected before persistence. The rule is fail-closed: if eligibility is uncertain, content is not captured.

The same native layer supports spatial requests. A mark is resolved into a referent: a source-linked object with time, application, location, geometry, available text, and evidence. Multiple referents can survive app switches and be related, such as “apply this historical pattern to this current function.” Pixels help describe a referent, but they are not its identity.

## 2. Local memory data plane

The memory data plane owns Locus’s canonical record. It stores an append-only journal, admitted evidence references, provenance, user decisions, corrections, deletion state, and delivery records. Search indexes, relationship views, summaries, and optional semantic indexes are derived from that record and can be rebuilt.

Memory matures in clear stages:

```text
short-lived checkpoint
  -> admitted evidence
  -> grounded episode
  -> candidate memory
  -> durable memory
```

A checkpoint supports near-term recall. Admitted evidence has passed capture policy and retains its source. A grounded episode connects evidence to a real span of work. A candidate is a possible useful fact, decision, open loop, or preference. Durable memory requires an explicit save, pin, confirmation, or another separately validated user-controlled rule.

Retrieval begins with dependable local methods: exact identifiers, source, time, text search, and direct relationships. Optional models can improve candidate selection, but recall must continue when they are missing or slow. Similarity, repetition, or an agent’s confidence cannot promote a claim into truth.

## 3. Control and privacy plane

The control plane decides what may enter memory, what a caller may retrieve, what may leave the Mac, and which actions require confirmation. It is the only path from a client request to memory operations.

Identity comes from the authenticated connection, not from fields supplied by a request. The control plane derives the caller’s permissions, applies source and deletion rules, enforces item and token limits, and requires visible approval for durable or destructive changes.

Capture, retention, promotion, and sharing remain separate controls. Allowing an app to be observed does not automatically make its content permanent or available to an agent. Changing an agent, workspace, destination, or payload after review creates a new preview.

Every outbound delivery is recorded before the first byte is sent. A confirmed acknowledgement marks success; an interrupted transfer remains a possible external copy. Locus can delete its own evidence and indexes, but it does not claim to erase a transcript or backup controlled by another tool.

## 4. Bounded agent context layer

Agents never receive the raw archive by default. For each request, Locus builds a bounded context package containing only the current referents, relevant memory, supporting evidence, sources, omissions, and the user’s instruction.

The final serialized package is hashed and paired with a receipt. The review surface can therefore show exactly what is being shared and where it is going. If policy, correction state, deletion state, destination, or content changes, the old package is no longer valid.

There are two equal ways to use this layer:

- **Pull:** an authorized agent asks Locus for current context or recall.
- **Push:** the user points or circles in the Mac interface, reviews the target and disclosure, then sends one explicit turn to an agent.

Both paths use the same memory rules, provenance, limits, and receipts. Neither is a continuous background feed.

## 5. Replaceable agent adapters

Agent adapters translate the shared Locus contract into the capabilities of Codex, Claude Code, Cursor, Hermes, or another tool. They may discover or resume a session, select a workspace, dispatch one turn, stream a response, cancel, request a bounded expansion, and acknowledge delivery when the connected agent supports those operations.

Adapters do not enter the memory or privacy layers and do not invent capabilities the agent lacks. Replacing an adapter cannot change what Locus stores, what the user approved, or how context is receipted. This creates agent-independent memory that is portable across agents and prevents personal context from becoming locked to one vendor.

Agent output returns as sourced agent evidence or a proposal, not as automatic truth. A write or destructive action must show its target and effect before approval. Accepted results may become grounded outcomes; rejected or corrected results remain part of the auditable history.

## Correction, deletion, and reflection

Corrections append a successor and explicitly supersede the older interpretation. Original evidence is not silently rewritten. Supported claims that conflict remain disputed until the user or stronger evidence resolves them.

Deletion blocks reads first, then removes owned evidence, projections, caches, and model inputs. Deletion guards prevent old managed snapshots or delayed workers from restoring deleted identifiers. Rebuilds apply deletion state before publishing searchable views.

Personalized reflection runs under the same boundaries. A versioned user policy can ask Locus to lightly “daydream” about unfinished work, promises, repeated friction, related ideas, or decisions worth reviewing. Each result cites evidence and explains why it surfaced. Reflection cannot widen capture, override exclusions, rewrite evidence, promote itself, or send content to an agent without the normal review path.

Together, these layers create one governed context system: native where macOS access matters, local where personal memory lives, explicit where data leaves the machine, and replaceable where agents connect.
