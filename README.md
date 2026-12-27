# Twiggy Genie

A Twiggy food-ordering application using FastAPI, hardened SQLite (`WAL` + `BEGIN IMMEDIATE`), the official Python MCP SDK (`FastMCP` Streamable HTTP at `/mcp`), Google Gemini (`google-genai`) streaming MCP function calling, backend-controlled confirmation delivery acknowledgement (`POST /api/chat/ack`), and the organiser-provided v1 dataset (`restaurants.json`, `dishes.json`, `intents.json`).

## Setup

Use Python 3.12+. On Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
copy .env.example .env
# Add your GEMINI_API_KEY to .env
python -m uvicorn main:app --port 8000 --workers 1
```

Development dependencies: `python -m pip install -r requirements-dev.txt`

### Frontend (React + Vite + Tailwind)

```powershell
cd frontend
npm ci
npm run build   # Builds frontend/dist served automatically by FastAPI at GET /
# Or for local hot-reload dev (proxies /api and /mcp to :8000):
npm run dev
```

Frontend checks: `npm run typecheck`, `npm run lint`, `npm test`, `npm run build`.

## Verification & Evaluation

```sh
python -m pytest -v tests/
python test_official.py
python test_mcp.py
python evaluate.py --mode rule
python tests/browser_e2e_phase7.py
```

Phase 7 results:
- `python -m pytest -v tests/`: **48/48 passed** (including Phase 7 runtime `rank_eligible_dishes`, `derived_cleared_at` preference clearing protection, and `frontend/dist` serving).
- `test_official.py` & `test_mcp.py`: **passed**.
- Frontend (`frontend/`): `typecheck` **0 errors**, `lint` **0 warnings**, `vitest` **3/3 passed**, `vite build` **passed**.
- Playwright E2E (`tests/browser_e2e_phase7.py`): **11/11 passed** with 10 screenshots in `screenshots/`.
- `evaluate.py --mode rule`: **25/40 passed**, **0** constraint violations, **0** fallback count (`cost_status: "rule_based_no_model"`), **647.1 ms** mean latency.
