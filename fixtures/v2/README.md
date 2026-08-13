# Memory Plane v2 conformance fixtures

`memory-plane-scenario.json` is the deterministic input for Gate 1. The runner
uses the scenario clock as its only clock and removes exactly the field names in
`normalized_clock_fields` before comparing replay bytes. Semantic valid-time
fields are never normalized away.

`expected-normalized-result.json` is generated from two independent in-memory
runs. It contains no captured user content, storage path, credential, provider
object, model output, or live-agent identifier.
