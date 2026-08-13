# NativeSeam (Gate 5 native half)

Smallest vertically testable seam between **AmbientCore** (capture/policy) and **SpatialLoop** (attention/disclosure).

Owns only native wiring under `macos/NativeSeam/**`. No SQLite, no Python persistence, no live agent claims.

## What it proves

1. Fail-closed pre-persistence source policy — Locus + Codex denied before any sink bytes.
2. AmbientCore `VisualCheckpointV1` admitted into a **bounded** in-memory sink (`BoundedAdmittedCheckpointSink`).
3. Selection evidence with AX when available and an **honest pixels-only** fallback when not.
4. Two-app `ReferentGraph` preservation.
5. Existing SpatialLoop disclosure / fake-session confirm flow (confirm-card + Escape ink clear retained).

## Build & verify

```sh
cd macos/AmbientCore && swift build && swift run AmbientProbe --synthetic
cd ../SpatialLoop && swift build && swift run SpatialLoopVerify
cd ../NativeSeam && swift build && swift run NativeSeamVerify
# Full Xcode only:
swift test
```

## Limitations

- Live deep AX selection extraction is not claimed; trusted AX returns document/bounds honesty note.
- Sink is in-memory only by design (Gate 5 native half).
- No network, no real Codex/Hermes adapters.
