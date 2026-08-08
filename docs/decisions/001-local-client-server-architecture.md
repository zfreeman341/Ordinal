# ADR 001: Local client-server architecture

## Status

Accepted

## Context

Ordinal is initially a personal tool running on one computer. It needs a rich,
responsive draft interface, durable state for several leagues, data ingestion
pipelines, and adapters for Yahoo and ESPN. The data and AI work benefit from
Python's ecosystem, while the interactive interface benefits from React and
TypeScript.

## Decision

Use a React/Vite single-page application backed by one FastAPI process. FastAPI
is the only component allowed to access SQLite or execute domain rules.

Use SQLite in WAL mode with foreign-key enforcement. Keep provider-specific
payloads outside the canonical domain model and translate them through adapter
and pipeline boundaries.

During development, Vite proxies `/api` requests to FastAPI. For normal local
use, FastAPI may later serve the compiled frontend so Ordinal can run as one
process.

## Consequences

- The frontend and backend can evolve independently behind an OpenAPI contract.
- Python can own ETL, validation, ranking, and AI-assisted extraction.
- SQLite avoids operating a database server for one local user.
- Development requires two processes until static frontend serving is added.
- API types cross a language boundary, so a generated TypeScript client will be
  introduced before the API surface becomes large.
- A hosted multi-user version would require revisiting authentication,
  concurrency, background jobs, and likely PostgreSQL.

