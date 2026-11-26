# Postmortem corpus

Markdown postmortems the agent searches with BM25 (`search_postmortems`). One incident per
file, fixed sections **Symptoms**, **Cause**, **Fix**; the header lines (`services`,
`alerts`) are indexed with every section.

- `origin: real` — happened on the kind cluster while the observability stack was set up
  (see `docs/observability-progress.md`).
- `origin: synthetic` — written for retrieval tests; plausible for SmartHR dev, never happened.

Adding a file changes the index version (content hash) shown in every search result.
