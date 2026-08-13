# Locus contracts v1

These Draft 2020-12 JSON Schemas are the language-neutral Phase 1 boundary. Object fields not
declared by a schema are rejected where `additionalProperties` is `false`. In particular,
`WireAgentContextRequest.payload` is also recursively checked for `client_id`, `principal_id`,
`authenticated_role`, `capability_token_ref`, `allowed_scopes`, `effective_scopes`, and
`transport_session_ref`; a transport must perform that check before dispatch.

For v1 hashes, serialize the validated value as UTF-8 JSON after omitting absent/null optional fields,
sort every object's keys by Unicode code point, retain array order, emit strings without ASCII
escaping, and use `,` and `:` with no surrounding whitespace. The fixture domain uses no floating
point numbers. `ContextReceipt.serialized_hash` is lowercase SHA-256 of those exact bytes prefixed by
`sha256:`.

The Phase 1 fallback token counter recursively counts whitespace-delimited words in every serialized
object key and string value, counts other non-null/non-boolean scalars as one, and sums array items.
Governance recomputes the count; producer- or caller-declared counts are not trusted. A target-agent
tokenizer may replace this conservative fixture counter later without widening the governed ceiling.

Schema files are generated deterministically with:

```sh
uv run --project backend locus-export-schemas
```
