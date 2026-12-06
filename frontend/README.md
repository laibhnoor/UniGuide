# UniGuide AI: frontend

React 19 + TypeScript + Tailwind CSS 4, built with Vite. A public chat UI over the UniGuide API.

## Run

```powershell
# terminal 1: backend (from the repo root, with Docker services up)
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000

# terminal 2: frontend
cd frontend
npm install
npm run dev          # http://127.0.0.1:5180
```

The dev server proxies `/api` to `http://127.0.0.1:8000` (override with `VITE_API_PROXY`), so the browser only
talks to one origin and no CORS configuration is needed. Port 5180 is strict on purpose: 5173 is commonly taken
by other Vite projects.

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | dev server with hot reload |
| `npm test` | Vitest + Testing Library (66 tests) |
| `npm run typecheck` | `tsc --noEmit` |
| `npm run build` | type-check, then production build into `dist/` |

For a production deployment serve `dist/` behind the same origin as the API (a reverse proxy routing `/api`),
or set `VITE_API_BASE` at build time to the API's origin and add that origin to the backend's `CORS_ORIGINS`.

## What the UI does

- Scoped to **NUST** (shown as a fixed label in the header) with a level filter (Both / UG / PG). Every question is
  sent with `universities: ["nust"]`. To add a university later, extend the header and the `UNIVERSITIES` constant
  in `src/App.tsx`.
- **Black-and-white design**: only black, white and neutral grays. Notices are told apart by border style, not
  color. `src/theme.test.ts` fails if a hued Tailwind color is ever added.
- **Light / dark switch** (sun/moon button in the header). Until you choose, it follows your operating system
  (live); after you choose, your choice is remembered in `localStorage` and wins. An inline script in
  `index.html` applies it before first paint so there is no flash. Dark mode is a `dark` class on `<html>`
  (`@custom-variant dark` in `src/index.css`), implemented in `src/useTheme.ts`.
- Answers show `[n]` markers that link to **source cards**: handbook, version, chapter or annex, section, printed
  page(s) plus PDF page(s), verbatim quotes checked by the backend, and the full passage on demand.
- Abstentions ("not found in the handbooks") look different from answers and are never presented as policy.
- Notices: missing handbook, removed unverified statements, and older-vs-current version conflicts with a
  side-by-side excerpt view.
- Follow-up questions keep the conversation session; **New chat** starts a fresh one.
- 👍/👎 feedback, loading state, retry on failure, friendly messages for rate limiting, light and dark themes
  (follows the OS), reduced-motion support, keyboard and screen-reader friendly.

## Security

The frontend contains no API keys. Only the backend talks to the LLM provider; the browser sends questions to `/api`.
A backend test fails if the provider key name ever appears under `frontend/`.
