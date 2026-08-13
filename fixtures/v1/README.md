# Phase 1 deterministic corpus

`synthetic-scenario.json` contains identifiers and synthetic-only text controls for the headless
conformance run. `expected-normalized-result.json` is regenerated only when a versioned behavioral
contract intentionally changes.

Normalization recursively sorts JSON object keys and removes these clock-only fields before replay
comparison: `attempted_at`, `committed_at`, `compiled_at`, `computed_at`, `created_at`, `evaluated_at`,
`expires_at`, `finalized_at`, `generated_at`, `issued_at`, `occurred_at`, `recorded_at`, and
`started_at`. Semantic acceptance time remains present. No ids, content, scopes, hashes, policy or
correction/deletion epochs, delivery outcomes, or provenance fields are normalized away.
