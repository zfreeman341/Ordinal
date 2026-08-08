# Ordinal

Ordinal is a local-first fantasy football draft tool. It will combine traceable
analysis, league-specific rules, and live or manual draft picks into an
explainable draft board.

## Current MVP

- Stateful snake-draft sessions with configurable scoring, roster construction,
  team count, and user draft position
- Manual picks plus roster-constrained ESPN-order simulation
- A persisted source basket containing ESPN experimental projections, Fantasy
  Football Calculator ADP, and official MyFantasyLeague ADP
- Source weights learned from prior-season within-position rank accuracy
- League-specific replacement baselines and VORP
- One-following-turn look-ahead that uses ADP only to estimate availability
- Visible source weights, projection confidence, and per-player reasoning

The engine is an evidence-backed MVP, not a validated win-probability model.
Current limitations include one-season source calibration, name-based
cross-source identity, an undocumented ESPN projection endpoint, and no
injury/news adjustment. See
[`docs/decisions/003-reliability-weighted-vorp.md`](docs/decisions/003-reliability-weighted-vorp.md).

## Architecture

- `apps/web`: React and TypeScript single-page application built with Vite
- `apps/api`: FastAPI application, ETL pipelines, and domain logic
- `data`: local SQLite database and imported source snapshots
- `docs/decisions`: architecture decision records

FastAPI owns persistence and business logic. The React application communicates
with it through HTTP; a generated OpenAPI client will replace handwritten
request types as the API grows.

## Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Node.js 22.12+
- npm 10+

If you use `nvm`, run `nvm install && nvm use` from the repository root.

## Local development

Install dependencies:

```bash
uv sync --project apps/api
npm --prefix apps/web install
```

Start the API:

```bash
cd apps/api
uv run ordinal-api
```

In a second terminal, start the web application:

```bash
cd apps/web
npm run dev
```

Open `http://localhost:5173`. API documentation is available at
`http://127.0.0.1:8000/docs`.

## Verification

```bash
cd apps/api
uv run ruff check .
uv run pytest

cd ../web
npm run lint
npm run build
```

The SQLite database is created at `data/ordinal.db` and is intentionally ignored
by Git.

