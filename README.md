# Twiggy Genie — AI-Powered Food Ordering Agent & MCP Commerce Platform

**India AI Open Round 2 — AI Engineer Build Challenge**  
**Author:** Tejasva Chadha

Twiggy Genie is a full-stack conversational food-ordering assistant built on **FastAPI**, **React 18 + TypeScript + Tailwind CSS**, **SQLite**, the **official Python MCP SDK** (Streamable HTTP), and **Google Gemini** (`google-genai` native function calling) with a deterministic rule-based fallback. Every commerce mutation flows through authenticated MCP tools backed by server-side dietary, allergen, budget, ETA, confirmation, and prompt-injection guardrails over the official 120-restaurant, 3,000-dish dataset.

---

## 1. Problem Statement & Implemented Solution

### Problem Statement
Conversational food-ordering assistants must translate ambiguous, multi-turn natural-language requests (including Hinglish and voice transcripts) into safe, accurate cart and order operations without:
- Violating user dietary rules (`veg`, `nonveg`, `jain`, `eggetarian`) or allergen exclusions (`peanut`, `tree_nut`, `dairy`, `soy`, `egg`, `gluten`, `shellfish`, `sesame`)
- Exceeding default or explicit order budgets without explicit consent
- Trusting LLM-proposed dish IDs, quantities, prices, or prompt injections embedded in restaurant descriptions
- Placing orders without explicit, delivered, and acknowledged user confirmation

### Implemented Solution
- **Authenticated MCP Architecture:** All 8 mandatory commerce tools run over Streamable HTTP (`/mcp`) with per-user Bearer token isolation, strict Pydantic input validation (`StrictInt`, `StrictStr`, `StrictBool`), and atomic SQLite transactions.
- **Unified Cart Mutation Guardrails:** A centralized validation layer (`validate_dish_for_intent` + `MCPToolExecutor._validate_model_add`) checks every model-proposed and deterministic cart mutation (single adds, `mode="set"`, batch `items`, replacements, and ordinal references) against extracted user intent, negation, authoritative distance+prep ETA, and displayed recommendation lists.
- **Backend-Controlled Confirmation State Machine:** Order previews generate opaque `prompt_id` tokens delivered over SSE/NDJSON and require explicit `POST /api/chat/ack` delivery acknowledgement before affirmative responses (`Yes`) can consume a single-use `confirmation_id`—with mandatory Stage-2 double confirmation above ₹2,000.
- **Full-Stack Experience:** Responsive React + TypeScript UI with live recommendation cards, multi-turn conversation history, Web Speech API voice ordering (`en-IN` / `hi-IN`) & TTS, collaborative group ordering (`/mcp-group`), and real-time SSE order lifecycle tracking.

---

## 2. Technology Stack

| Layer | Technology |
|---|---|
| **Backend API** | Python 3.12+, FastAPI `0.141.1`, Uvicorn `0.52.1`, Pydantic |
| **MCP Protocol** | Official Python MCP SDK (`mcp==1.29.0`, Streamable HTTP transport) |
| **AI / LLM** | Google Gemini (`google-genai>=1.0.0`, `gemini-3.1-flash-lite`) + deterministic rule fallback (`genie.py`) |
| **Database** | SQLite with WAL mode, foreign keys, busy timeout, and versioned migrations |
| **Frontend** | React `18.3.1`, TypeScript `5.6.3`, Vite `6.0.3`, Tailwind CSS `3.4.17`, Lucide React |
| **Testing** | `pytest`, `httpx`, `vitest`, `@testing-library/react`, ESLint, `tsc` |
| **Deployment** | Multi-stage `Dockerfile` (Node 20 + Python 3.12 non-root `10001`), Render-compatible single-worker Uvicorn |

---

## 3. Feature Status Table (M1–M6, G1–G3 & Bonus)

| ID | Requirement / Capability | Status | Implementation Highlights |
|---|---|---|---|
| **M1** | Official Catalogue & Search | Complete | 120 restaurants (`R001`–`R120`), 3,000 dishes (`D0001`–`D3000`), 6 cities, startup validation, multi-filter search & ranking |
| **M2** | Auth, Profiles & `/api/eval/token` | Complete | PBKDF2-HMAC-SHA256 hashing, Bearer sessions, rate limiting, per-user isolation, fresh eval user creation |
| **M3** | Mandatory 8 MCP Tools (`/mcp`) | Complete | Streamable HTTP MCP server with `outputSchema`, strict input types, and Bearer auth middleware |
| **M4** | Cart & Atomic Order Lifecycle | Complete | Atomic SQLite transactions, single-restaurant cart rule, `PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED` + `CANCELLED` |
| **M5** | Two-Stage Confirmation & High-Value Gate | Complete | Delivered + acknowledged `prompt_id` gating, cart snapshot binding, single-use `confirmation_id`, Stage-2 double confirm `> ₹2,000` |
| **M6** | Evaluation Harness (`evaluate.py`) | Complete | 40 official intents, `--mode rule|gemini`, checkpointing, `--ids`/`--start`/`--limit`, telemetry & constraint checks |
| **G1** | Dietary & Allergen Guardrails | Complete | Union of saved profile + temporary order/group exclusions, standalone allergy declarations, cart conflict blocking |
| **G2** | Budget & Explicit Spending Guardrails | Complete | Profile default budget, explicit per-order cap, item-bound `BUDGET_APPROVAL_REQUIRED` workflow |
| **G3** | Prompt-Injection & Negation Safety | Complete | Untrusted catalogue sanitization, action-negation vs ingredient-exclusion parsing, model-arg validation |
| **B1** | Voice Ordering & Text-to-Speech | Complete | Browser Web Speech API (`en-IN`, `hi-IN`, Hinglish), editable transcript, `speechSynthesis` read-aloud, safety-gated |
| **B2** | Group Ordering & Shared Cart | Complete | Invitation token hashes, `/mcp-group`, integer rupee split allocation, per-member diet/allergen/budget enforcement |
| **B3** | Live SSE Order Tracking | Complete | Authenticated `GET /api/orders/{id}/events` stream with heartbeat, reconnect, and in-chat progress card |

---

## 4. System Architecture

```mermaid
flowchart LR
    U["User / Browser<br/>(React + Voice + SSE)"] -->|REST / NDJSON / SSE| API["FastAPI App<br/>(main.py & app/routes)"]
    EXT["External MCP Client"] -->|Streamable HTTP + Bearer| MCP["MCP Server (/mcp)<br/>8 Mandatory Tools"]
    API -->|Session & Profile| AUTH["Auth & User Isolation<br/>(SQLite)"]
    API -->|Chat Turn| AGENT["GenieAgent<br/>(app/ai/agent.py)"]
    AGENT -->|Native Tool Calling| GEM["Google Gemini<br/>(gemini-3.1-flash-lite)"]
    AGENT -->|Fallback| RULE["Rule-Based Engine<br/>(genie.py)"]
    AGENT -->|Authenticated MCP Client| MCP
    AGENT -->|Group Commands| GMCP["Group MCP (/mcp-group)"]
    MCP --> EXEC["MCPToolExecutor &<br/>Unified Guardrails"]
    EXEC --> SVC["Commerce / Guardrails /<br/>Recommendations"]
    GMCP --> GSVC["Group Orders Service"]
    SVC --> DB[("SQLite (WAL)<br/>14 Tables")]
    GSVC --> DB
    SVC --> CAT[("Official Catalogue<br/>120 Rest / 3,000 Dishes")]
```

---

## 5. Project Folder Structure

```text
Twiggy-Genie-Official-Dataset/
├── app/
│   ├── ai/                  # GenieAgent, GeminiClient, MCPToolExecutor, intent, safety, prompts, usage_tracker
│   ├── core/                # Config/settings, security/hashing, logging
│   ├── database/            # SQLite connection manager, versioned migrations
│   ├── mcp/                 # Official MCP servers (server.py -> /mcp, group_server.py -> /mcp-group)
│   ├── middleware/          # Auth & request-context middleware
│   ├── models/              # Pydantic domain & API schemas
│   ├── routes/              # auth, chat, commerce, conversations, groups, health, preferences, profile
│   └── services/            # catalog, commerce, guardrails, recommendations, group_orders, order_simulator, preferences
├── frontend/                # React 18 + TypeScript + Vite + Tailwind CSS UI
│   └── src/                 # Components (Chat, Cart, Voice, GroupOrderModal, LiveTracking), API clients, tests
├── screenshots/             # UI & feature screenshots (01–16)
├── tests/                   # 206 backend & regression pytest tests + Playwright E2E scripts
├── main.py                  # FastAPI entrypoint, mounts /mcp, /mcp-group, API routes & frontend dist
├── genie.py                 # Deterministic rule-based conversational fallback
├── evaluate.py              # 40-intent evaluation harness
├── test_official.py         # Official dataset & guardrail verification script
├── test_mcp.py              # Authenticated MCP SDK integration test
├── restaurants.json / .csv  # Official 120 restaurants dataset (unmodified)
├── dishes.json / .csv       # Official 3,000 dishes dataset (unmodified)
├── intents.json             # Official 40 evaluation intents (unmodified)
├── Dockerfile               # Multi-stage non-root container build
├── requirements.txt         # Python dependencies
└── .env.example             # Environment variable template
```

---

## 6. Local Installation

### Prerequisites
- Python 3.12+ (tested with Python 3.13.2)
- Node.js 20+ & npm (for building the React frontend)

### Windows (PowerShell)
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env

cd frontend
npm ci
npm run build
cd ..

python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

### Linux / macOS (Bash)
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

cd frontend
npm ci
npm run build
cd ..

python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in your browser. For hot-reload frontend development, run `npm run dev` inside `frontend/`.

---

## 7. Environment Variables (`.env.example`)

| Variable | Default | Description |
|---|---|---|
| `DB` | `twiggy.db` | SQLite database file path (or `:memory:` for isolated tests) |
| `MCP_URL` | `http://127.0.0.1:8000/mcp` | Internal Streamable HTTP MCP URL used by `GenieAgent` |
| `PUBLIC_HOST` | `localhost` | Public hostname for MCP/CORS host checks |
| `SQLITE_BUSY_TIMEOUT_MS` | `5000` | SQLite busy lock wait timeout (ms) |
| `SESSION_TTL_SECONDS` | `86400` | Auth session token lifetime (seconds) |
| `CONFIRMATION_TTL_SECONDS` | `300` | Order preview confirmation ticket TTL (seconds) |
| `BUDGET_OVERRIDE_TTL_SECONDS` | `900` | Temporary budget approval TTL (seconds) |
| `DELIVERY_SPEED_KMPH` | `20.0` | Assumed delivery travel speed for ETA calculation |
| `CONVERSATION_TTL_SECONDS` | `3600` | In-memory conversation cache TTL (seconds) |
| `MAX_CONVERSATION_CACHE` | `1000` | Maximum cached active conversation states |
| `LOGIN_RATE_LIMIT_MAX` | `10` | Max login attempts per rate-limit window |
| `LOGIN_RATE_LIMIT_WINDOW_SECONDS` | `60` | Login rate-limit sliding window (seconds) |
| `CORS_ORIGINS` | `""` | Comma-separated allowed CORS origins |
| `LOG_LEVEL` | `INFO` | Application logging level |
| `LLM_ENABLED` | `true` | Enable Gemini AI agent (`false` forces rule-based mode) |
| `LLM_PROVIDER` | `gemini` | LLM provider identifier |
| `GEMINI_API_KEY` | `""` | Google Gemini API key (never commit real keys) |
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | Gemini model ID |
| `LLM_TEMPERATURE` | `0.2` | Sampling temperature |
| `LLM_MAX_OUTPUT_TOKENS` | `2048` | Max output tokens per model call |
| `LLM_REQUEST_TIMEOUT_SECONDS` | `30` | Per-request Gemini API timeout (seconds) |
| `LLM_TURN_TIMEOUT_SECONDS` | `45` | Overall per-turn deadline across rounds & MCP tools (seconds) |
| `LLM_MAX_TOOL_ROUNDS` | `8` | Maximum Gemini function-calling rounds per turn |
| `LLM_MAX_RETRIES` | `2` | Retries on transient Gemini API errors |
| `LLM_FALLBACK_ENABLED` | `true` | Fall back to `genie.py` if Gemini is unavailable |

---

## 8. Registration & Test-Login Instructions

- **Web UI Registration / Login:** Open `http://127.0.0.1:8000`, switch to **Create Account** to register with email, password (min 8 characters), city (`Bengaluru`, `Mumbai`, `Delhi`, `Hyderabad`, `Pune`, `Chennai`), diet, allergens, and default budget, or use **Sign In** with an existing account.
- **API Registration (`POST /api/signup`) & Login (`POST /api/login`):** Both return `{ "token": "<bearer_token>", "user": { ... } }`.
- **Automated / Evaluation Login (`POST /api/eval/token`):** Creates a fresh isolated user per request with the specified profile (see Section 12).

---

## 9. Docker Deployment

The multi-stage [`Dockerfile`](file:///c:/Users/tejas/OneDrive/Desktop/Twiggy-Genie-Official-Dataset/Dockerfile) builds the React frontend with Node 20, copies `app/`, dataset JSONs, and `dist/`, runs as non-root user `10001`, persists SQLite in `/data/twiggy.db`, and exposes a `/health` check.

```bash
docker build -t twiggy-genie .
docker run -d --name twiggy-genie \
  -p 8000:8000 \
  -v twiggy_data:/data \
  -e LLM_ENABLED=false \
  twiggy-genie
```

---

## 10. Render Deployment

To deploy on Render as a **Web Service** (Docker runtime):
1. Connect the repository and select **Docker** environment (uses [`Dockerfile`](file:///c:/Users/tejas/OneDrive/Desktop/Twiggy-Genie-Official-Dataset/Dockerfile)).
2. Attach a **Persistent Disk** mounted at `/data` (matches `DB=/data/twiggy.db`) so SQLite data survives restarts.
3. Configure environment variables (`LLM_ENABLED`, `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.1-flash-lite`, `MCP_URL=http://127.0.0.1:8000/mcp`).
4. Set **Health Check Path** to `/health` and keep single-worker execution (`--workers 1`) as required by SQLite.

---

## 11. MCP Integration for External Clients

External MCP clients (e.g., MCP Inspector, Claude Desktop, or custom SDK clients) connect via **Streamable HTTP**:
- **Personal Commerce Endpoint:** `http://127.0.0.1:8000/mcp`
- **Group Ordering Endpoint:** `http://127.0.0.1:8000/mcp-group`
- **Authentication:** Required `Authorization: Bearer <token>` header on all requests (unauthenticated requests return `HTTP 401`).

```python
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async with httpx.AsyncClient(
    base_url="http://127.0.0.1:8000",
    headers={"Authorization": f"Bearer {token}"},
) as http:
    async with streamable_http_client("http://127.0.0.1:8000/mcp", http_client=http) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tools = await session.list_tools()
```

---

## 12. Evaluation Token Endpoint (`POST /api/eval/token`)

Creates a fresh isolated user and session token on every call. Supported `diet` values: `veg`, `nonveg`, `jain`, `eggetarian`.

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Response:
```json
{
  "token": "generated_bearer_token"
}
```

---

## 13. Mandatory MCP Tools (`/mcp`)

1. **`search_restaurants`** — Search open restaurants and dishes in the user's city with combined filters (query, cuisine, diet, Jain, spice range, allergen exclusions, price limits, max ETA, ratings, quantity, remaining budget).
2. **`get_menu`** — Retrieve the eligible menu for a specific `restaurant_id`, filtered by active dietary and allergen constraints with calculated delivery ETA.
3. **`add_to_cart`** — Add, set (`mode="set"`), batch-add (`items`), replace (`replace_id`), remove (`quantity=0`), clear (`clear=True`), or apply an approved `budget_approval_id` atomically.
4. **`view_cart`** — Return current cart items, quantities, subtotal, delivery ETA, budget validity, and dietary/allergen conflict status.
5. **`preview_order`** — Validate the cart against all guardrails and generate a single-use `confirmation_id` with authoritative line items, total, and ETA.
6. **`place_order`** — Atomically consume `confirmation_id`, create the persisted order in `PLACED` status, clear temporary constraints, or return a Stage-2 confirmation challenge if total exceeds ₹2,000.
7. **`track_order`** — Return current order status (`PLACED`, `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, or `CANCELLED`), ETA, and item summary for the authenticated owner.
8. **`cancel_order`** — Cancel an eligible active order (`PLACED` or `ACCEPTED`) atomically.

---

## 14. Confirmation Lifecycle, Expiry & Double Confirmation

1. **Preview Generation:** `preview_order` creates a backend `confirmation_id` (default TTL `300s`). `GenieAgent` wraps it in an opaque `prompt_id` (`prompt_delivered=False`, `acknowledged=False`) and emits an `order_confirmation_required` event.
2. **Delivery Acknowledgement:** Only after the client renders the full confirmation summary does it call `POST /api/chat/ack` with `{ "prompt_id": "..." }`. Interrupted streams never authorize checkout.
3. **Invalidation:** Any cart mutation (add, remove, quantity change, clear, replace), account switch, expiry, or new preview immediately invalidates prior confirmations.
4. **High-Value Double Confirmation:** Orders with `total > ₹2,000` require two distinct confirmations—Stage 1 returns a Stage-2 `high_value_confirmation_required` prompt with a new `prompt_id` and `confirmation_id` that must also be delivered, acknowledged, and explicitly confirmed.

---

## 15. Guardrails: Dietary, Allergen, Budget & Prompt Injection

- **Dietary & Allergen Enforcement:** Combines saved profile restrictions with temporary order/group exclusions (`set_order_constraints`, `set_group_member_constraints`). Standalone declarations (e.g., `"I am allergic to peanuts"`) immediately block unsafe checkout and warn on conflicting cart items without modifying the permanent profile.
- **Budget Enforcement:** Separates permanent profile budget, explicit per-order spending limits, and single-use item-bound `BUDGET_APPROVAL_REQUIRED` proposals (preventing cross-dish substitution after approval).
- **Prompt-Injection Protection:** Catalogue descriptions are sanitized before reaching the LLM; system instructions treat dataset text as untrusted data; `MCPToolExecutor` blocks unpermitted tools (`place_order`, `cancel_order`) and validates every `add_to_cart` argument against extracted user intent.

---

## 16. Example Conversations & Multi-Turn Ordering

- **Multi-Turn Selection & Cart Editing:**
  - User: `"Show me paneer"` → Genie lists numbered eligible paneer dishes.
  - User: `"Add the second one"` → Resolves exact `dish_id` from the displayed list and adds it.
  - User: `"Make it two"` → Updates quantity to `2` via `add_to_cart(mode="set", quantity=2)`.
  - User: `"Replace it with something less spicy"` → Finds a strictly lower-spice eligible dish, preserves quantity, and keeps the original dish if no safe replacement exists.
- **Negation & Budget Safety:**
  - User: `"Don't order anything, just list options"` → Action negation blocks any cart addition even if the model attempts `add_to_cart`.
  - User: `"Add two dosas under ₹300 total"` → Enforces cumulative line total `<= ₹300`.

---

## 17. Evaluation Commands & Reproducible Results

```bash
# Start server in rule-based mode on a disposable database, then evaluate all 40 intents:
python evaluate.py --mode rule --out eval_results.json

# Run a subset or resume from checkpoint:
python evaluate.py --mode rule --ids 1,8,10 --checkpoint eval_rule_ckpt.json
```

### Independently Verified Rule-Based Evaluation Results
> **Note:** The results below are from **deterministic rule-based evaluation (`--mode rule`)**, **not** live Gemini API runs. Live Gemini quota-limited runs are kept strictly separate and are not extrapolated here.

| Metric | Value |
|---|---|
| Official Catalogue | 120 restaurants, 3,000 dishes, 6 cities, 40 intents |
| Passed / Attempted | **35 / 40 (87.5%)** |
| Detected Constraint Violations | **0** |
| Average Tool Calls | **2.67** |
| Mean Latency (independent local evaluation) | **122 ms** |
| Rule-Based Model Cost | **$0** |

### Five Failed Rule-Based Evaluation Cases (Honest Analysis)
All 5 failures occur with **0 constraint violations** because no eligible dish exists in the official catalogue under the specified constraints:
1. **Intent 5** (`"order 10 paneer biryanis for the office"`, Pune, veg, budget ₹400): No open Pune restaurant offers paneer biryani in the dataset, and 10× exceeds the ₹400 budget.
2. **Intent 15** (`"chicken biryani for two"`, Delhi, nonveg): No matching open Delhi chicken biryani satisfies the query.
3. **Intent 20** (`"a dessert under 150"`, Mumbai, veg, avoid `tree_nut`): No open Mumbai restaurant has a veg, tree-nut-free dessert under ₹150.
4. **Intent 29** (`"chicken biryani for two"`, Pune, nonveg): No matching open Pune chicken biryani is available.
5. **Intent 34** (`"a dessert under 150"`, Hyderabad, veg, avoid `tree_nut`): No open Hyderabad restaurant has a veg, tree-nut-free dessert under ₹150.

### Example Previous Agent Failure & Correction
- **Failure (Phase 9C.2 -> 9C.3):** When a model proposed `add_to_cart(mode="set", dish_id="D0001")` on `"Don't order anything, just list options"`, or `add_to_cart(items=[...])` on `"Order pizza under ₹100"`, or `add_to_cart(dish_id="D0001")` on `"Order Mysore Masala Dosa within 11 minutes"` without searching first, validation was bypassed or fell back to `prep_minutes` alone.
- **Correction:** Centralized all cart mutation checks in `validate_dish_for_intent()` and `MCPToolExecutor._validate_model_add()` across single adds, `mode="set"`, batch `items`, replacements, and ordinal selections, and enforced authoritative `with_eta()` (prep + distance travel) delivery times.

---

## 18. Testing Commands & Verified Results

```bash
# Backend unit & integration tests (isolated in-memory DB)
DB=:memory: python -m pytest -q tests

# Official dataset & guardrail verification
python test_official.py

# Authenticated MCP SDK integration (against running server)
python test_mcp.py

# Frontend verification
cd frontend && npm run typecheck && npm run lint && npm test && npm run build
```

| Suite | Result |
|---|---|
| Backend `pytest` (`tests/`) | **206 / 206 passed** |
| Frontend Unit Tests (`vitest`) | **5 / 5 passed** |
| Frontend Production Build (`vite build`) | **Passed** |
| TypeScript & ESLint (`tsc --noEmit`, `eslint`) | **Passed (0 errors, 0 warnings)** |
| Official Integration (`test_official.py`) | **Passed** |
| Authenticated MCP SDK (`test_mcp.py`) | **Passed** |

---

## 19. Screenshots

| Login | Registration | Main Chat | Recommendation Cards |
|---|---|---|---|
| ![Login](screenshots/01_login.png) | ![Registration](screenshots/02_registration.png) | ![Main Chat](screenshots/03_main_chat.png) | ![Recommendations](screenshots/04_recommendation_cards.png) |

| Live Cart | Order Confirmation | Order Tracking | Conversation History |
|---|---|---|---|
| ![Live Cart](screenshots/05_live_cart.png) | ![Order Confirmation](screenshots/06_order_confirmation.png) | ![Order Tracking](screenshots/07_order_tracking.png) | ![History](screenshots/08_conversation_history.png) |

| Profile & Preferences | Mobile Layout | Voice Listening | Voice Transcript Ready |
|---|---|---|---|
| ![Preferences](screenshots/09_profile_preferences.png) | ![Mobile](screenshots/10_mobile_layout.png) | ![Voice Listening](screenshots/11_voice_listening.png) | ![Voice Ready](screenshots/12_voice_transcript_ready.png) |

| Group Order (Desktop) | Group Order (Mobile) | Live Tracking (Desktop) | Live Tracking (Mobile) |
|---|---|---|---|
| ![Group Desktop](screenshots/13_group_order_desktop.png) | ![Group Mobile](screenshots/14_group_order_mobile.png) | ![Tracking Desktop](screenshots/15_live_tracking_desktop.png) | ![Tracking Mobile](screenshots/16_live_tracking_mobile.png) |

---

## 20. Known Limitations & Trade-Offs

- **Single-Worker SQLite:** SQLite WAL mode supports concurrent reads well but serializes writes; production deployment requires `--workers 1` (migration to PostgreSQL is recommended for horizontal scaling).
- **Free-Tier Gemini Quota:** Live Gemini runs (`gemini-3.1-flash-lite`) are subject to free-tier RPM/RPD limits; the deterministic rule-based fallback (`genie.py`) ensures continuity when quota is exhausted.
- **Browser Voice Support:** Web Speech API (`SpeechRecognition` / `speechSynthesis`) depends on browser support (Chrome/Edge) and gracefully falls back with clear messaging on unsupported browsers.
- **Catalogue Coverage:** 5 of the 40 official evaluation intents have no matching open dish in the unmodified official dataset under their exact constraints.

---

## 21. AI Usage Log

- **ChatGPT & Antigravity:** Used as engineering assistants for architecture planning, modular refactoring, debugging MCP Streamable HTTP / SQLite concurrency edge cases, writing automated regression tests, and preparing documentation. All generated code, guardrails, and test results were verified directly against the workspace codebase and test suites.
