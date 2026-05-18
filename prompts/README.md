# ED — Prompt Library

This directory contains prompt templates for each LLM call in the pipeline.
ED's SOUL.md is always prepended as the system prompt.

## Prompts

| File | Module | Purpose |
|------|--------|---------|
| `research_query.md` | research.py | Generate search queries from transcript |
| `draft_article.md` | draft.py | Generate the article (inline in code) |
| `verify_claims.md` | verify.py | Verify claims against sources |
| `humanize.md` | draft.py (future) | Final humanization pass |

The actual prompt content is built programmatically in each module —
the transcript, sources, and angle are injected at runtime.
