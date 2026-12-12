# AI Gateway dashboard

The web UI for AI Gateway: overview, request explorer with per-request traces, a streaming playground,
API keys, limits, guardrails, policies, users and settings. Built with Next.js (App Router).

## Run it

```bash
npm ci
API_URL=http://localhost:8000 npm run dev   # http://localhost:3000
```

`API_URL` is read at runtime by `/api/config`, so one build works against any backend
(`NEXT_PUBLIC_API_URL` is used as a fallback). The backend must list the dashboard's origin in `CORS_ORIGINS`.

## Checks

```bash
npm run lint
npx tsc --noEmit
npm run build
```

Code layout: `app/(app)/*` are the signed-in pages, `components/` holds the shell, charts, tables and
dialogs, `lib/` holds the API client, types and formatting. Styles live in `app/globals.css`.
