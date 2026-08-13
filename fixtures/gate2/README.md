# Gate 2 synthetic persistence fixture

This fixture contains invented text and owned identifiers only. It is safe for deterministic
crash/restart tests and must never be replaced with captured user data.

Run it with:

```sh
uv run --project backend python -m locus.data_plane.storage.gate
```

The harness uses `DeterministicFakeEnvelopeNotCryptography` and
`InMemoryFakeDeletionWatermarkNotKeychain`. They are test doubles, not encryption or Keychain
implementations. The normalized output is content-free: it reports identifiers, counts, states, and
hashes but no evidence text or source locator.
