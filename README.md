# Ordinal

Ordinal is a local-first fantasy football draft tool. It will combine traceable
analysis, league-specific rules, and live or manual draft picks into an
explainable draft board.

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

