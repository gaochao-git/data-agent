# Vendored Archify ERD renderer

Copied from the local Archify repository at commit `7c60afd49a38c8b3475acd426df907494669e956` (see `UPSTREAM.txt`).
Only the ERD renderer import closure, its template/assets/schemas/locales and the
explainer reader bundle are vendored here. The original license notices are kept
in `LICENSE`, `LICENSE-MIT`, `NOTICE`, and `THIRD_PARTY_NOTICES.md`.

Entry: `renderers/erd/render-erd.mjs` (Node.js 18+).

This copy is intentionally isolated under `knowledge_app/vendor`; it may be
updated by recopying the same dependency closure from upstream Archify.
