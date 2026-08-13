# AmbientCore

AmbientCore is Locus's permission-free, independently testable ambient-capture substrate. It owns
source identity, pre-delivery ScreenCaptureKit filtering, wall/monotonic time alignment, bounded
change gating, a cancellable serialized pipeline, content-free instrumentation, and v1
`VisualCheckpoint`-compatible output. It does not own persistence, UI, OCR, models, memory, agent
transport, audio, clipboard, or keystroke capture.

## Privacy boundary

The live source compiles eligible application policy into an including-windows ScreenCaptureKit
allowlist before starting `SCStream`. Unknown applications/windows, Locus, login/lock surfaces,
denied bundle identifiers, and denied windows are absent from that filter. Newly appearing windows
also remain absent until a deliberate filter recompile. The serialized pipeline evaluates the source
policy again before queueing and again before a sink call. Excluded candidates are never materialized
and no excluded content bytes are offered to a sink.

The filter is deliberately fail-closed. If no eligible application can be proved, live capture does
not start. ScreenCaptureKit is configured with audio disabled and the cursor hidden. AmbientCore has
no persistence implementation.

## Build and test

Run from this directory:

```sh
swift build
swift test
swift run AmbientProbe --synthetic
```

Synthetic mode is the default, is deterministic, uses no real screen content, requests no
permissions, and ends with `PASS synthetic_summary`.

`swift test` requires the XCTest support shipped with full Xcode. A Command Line Tools-only host can
build and run the non-XCTest targets but reports `XCTest not available`; run the exact deferred
validation command after selecting a full Xcode developer directory:

```sh
swift test
```

## Optional manual live probe

The live probe is opt-in and intentionally requires a second acknowledgement flag:

```sh
swift run AmbientProbe --live --acknowledge-screen-recording
```

Before calling ScreenCaptureKit, the probe explains why macOS may request Screen Recording and what
the run does. It runs for five seconds, never creates files or a database, never encodes or sends a
frame to a content sink, prints only aggregate counts/latencies/drop reasons, disables audio, and
stops the stream on completion or cancellation. `--live` without the acknowledgement prints the
explanation and exits without invoking ScreenCaptureKit.

The live permission path, lock/login behavior, multi-display behavior, and real CPU, RSS, thermal,
battery, and energy gates require manual hardware testing with a signed application. This package
does not claim those measurements. The probe's metrics are content-free and never include window
titles, URLs, document names, captured text, or pixels.

## Package layout

- `Models.swift`: source/time/transition/frame models and exact v1-compatible DTOs.
- `SourcePolicy.swift`: fail-closed source decisions and pure exclusion-plan compilation.
- `ChangeGate.swift`: exact, bounded near-duplicate, throttle, and conservative noise decisions.
- `Pipeline.swift`: one serialized, bounded, cancellable owner and sink boundary.
- `Workspace.swift`: NSWorkspace alignment plus an Accessibility capability protocol/probe.
- `LiveScreenCaptureSource.swift`: opt-in ScreenCaptureKit filter and short-lived live source.
- `Synthetic.swift`: deterministic source and permission-free acceptance scenario.
- `Instrumentation.swift`: OSSignposter intervals/events and content-free counters.
