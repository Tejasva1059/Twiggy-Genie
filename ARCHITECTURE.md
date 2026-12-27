# Twiggy Genie — System Architecture

This document describes the implemented architecture of **Twiggy Genie** based on the current codebase (`main.py`, `app/`, `genie.py`, `frontend/`, and `evaluate.py`).

---

## 1. High-Level Architecture

```mermaid
flowchart TB
    subgraph Client["Browser / External Clients"]
        UI["React 18 + TypeScript SPA<br/>(Voice, Group Modal, SSE Tracking)"]
        EXT["External MCP Clients<br/>(MCP Inspector / SDK)"]
    end

    subgraph App["FastAPI Application (main.py)"]
        MW["Auth & Context Middleware<br/>(app/middleware)"]
        ROUTES["REST & SSE Routes<br/>(app/routes/*)"]
        MCP["Personal MCP Server (/mcp)<br/>app/mcp/server.py"]
        GMCP["Group MCP Server (/mcp-group)<br/>app/mcp/group_server.py"]
    end

    subgraph AI["AI Orchestration (app/ai)"]
        AGENT["GenieAgent (agent.py)"]
        INTENT["Intent Extractor (intent.py)"]
        EXEC["MCPToolExecutor (tool_executor.py)"]
        SAFETY["Safety & Confirmation Renderer (safety.py)"]
        GEMINI["GeminiClient (gemini_client.py)"]
        RULE["Rule Fallback (genie.py)"]
    end

    subgraph Services["Domain Services (app/services)"]
        CAT["Catalog & Validation (catalog.py)"]
        COMM["Commerce & Guardrails<br/>(commerce.py, guardrails.py)"]
        REC["Recommendations (recommendations.py)"]
        GRP["Group Orders (group_orders.py)"]
        SIM["Order Lifecycle Simulator (order_simulator.py)"]
    end

    subgraph Storage["Persistence & Dataset"]
        DB[("SQLite (WAL Mode)<br/>app/database/db.py")]
        DATA[("Official JSON Dataset<br/>120 Restaurants / 3,000 Dishes")]
    end

    UI -->|REST + Bearer / NDJSON / SSE| ROUTES
    EXT -->|Streamable HTTP + Bearer| MCP
    ROUTES --> MW --> AGENT
    ROUTES --> COMM
    ROUTES --> GRP
    AGENT --> INTENT
    AGENT --> GEMINI
    AGENT --> RULE
    AGENT -->|Authenticated MCP Client| MCP
    AGENT -->|Authenticated Group MCP| GMCP
    AGENT --> EXEC
    EXEC --> MCP
    MCP --> COMM
    GMCP --> GRP
    COMM --> CAT
    COMM --> REC
    COMM --> DB
    GRP --> DB
    SIM --> DB
    CAT --> DATA
```

---

## 2. Database Schema & Entity Relationships

Versioned migrations in `app/database/migrations.py` manage 14 SQLite tables with foreign-key enforcement (`PRAGMA foreign_keys = ON`), WAL journaling (`PRAGMA journal_mode = WAL`), and configurable `busy_timeout`.

```mermaid
erDiagram
    users ||--o{ sessions : "has"
    users ||--o{ orders : "places"
    users ||--o{ conversations : "owns"
    users ||--o{ chat_sessions : "owns"
    chat_sessions ||--o{ chat_messages : "contains"
    users ||--o| user_preferences : "configures"
    users ||--o{ group_orders : "owns"
    group_orders ||--o{ group_members : "includes"
    group_orders ||--o{ group_invitations : "issues"
    group_orders ||--o{ group_cart_items : "holds"
    group_orders ||--o{ group_activity : "logs"
    group_orders ||--o{ group_member_constraints : "enforces"

    users {
        int id PK
        string email UK
        string password_hash
        string city
        string diet
        string allergens_json
        int budget
    }
    sessions {
        string token_hash PK
        int user_id FK
        float expires_at
    }
    orders {
        string order_id PK
        int user_id FK
        string restaurant_id
        string status
        int total
        string items_json
        float created_at
    }
    group_orders {
        string group_id PK
        int owner_user_id FK
        string restaurant_id
        string status
        int group_budget
        int cart_version
    }
```

Additional tables: `schema_migrations` (tracks applied migration versions) and `conversations` (stores serialized per-user agent state, temporary cart/order constraints, and pending confirmations).

---

## 3. Authentication & User Isolation

- **Password Security (`app/core/security.py`):** Emails are normalized (`.strip().lower()`); passwords (minimum 8 chars) are hashed using PBKDF2-HMAC-SHA256 with per-user salts. Password hashes are never returned in API responses.
- **Session Tokens:** Cryptographically random Bearer tokens are stored as SHA-256 digests in `sessions` with `SESSION_TTL_SECONDS` expiry. Login endpoints enforce sliding-window rate limiting (`LOGIN_RATE_LIMIT_MAX`).
- **Evaluation Token (`POST /api/eval/token`):** Atomically creates a brand-new isolated user and Bearer session per request.
- **User Isolation (`app/middleware/`):** Every REST, SSE, and MCP request resolves the authenticated `user_id` from the Bearer token and scopes all database queries, carts, orders, conversations, and group memberships to that `user_id`. Cross-user access returns `403` or `404`.

---

## 4. MCP Request & Response Flow

1. `main.py` mounts the official Python MCP SDK Streamable HTTP apps at `/mcp` (`app/mcp/server.py`) and `/mcp-group` (`app/mcp/group_server.py`).
2. Incoming requests pass through authentication middleware (`401 Unauthorized` if Bearer token is missing/invalid) and set the per-request user context.
3. Tool inputs are validated at the MCP schema boundary using strict Pydantic types (`StrictStr`, `StrictInt`, `StrictBool`, `CartItemInput`) so invalid types (e.g. `quantity: true`, `"2"`, `1.5`) are rejected before coercion.
4. Tools invoke shared commerce/group services and return structured outputs conforming to each tool's `outputSchema`.

---

## 5. Gemini Tool-Calling Workflow

1. `GenieAgent.handle_message()` (`app/ai/agent.py`) discovers allowlisted MCP tools via `mcp_tools_to_gemini_declarations()` (`app/ai/tool_registry.py`), excluding `place_order` and `cancel_order` from model-callable declarations.
2. `GeminiClient.generate_stream()` (`app/ai/gemini_client.py`) streams responses from `gemini-3.1-flash-lite` under both `LLM_REQUEST_TIMEOUT_SECONDS` (30s) and an overall `turn_deadline` (`LLM_TURN_TIMEOUT_SECONDS`, 45s).
3. `MCPToolExecutor.execute()` (`app/ai/tool_executor.py`) intercepts every model tool call:
   - Blocks non-allowlisted tools (`TOOL_NOT_PERMITTED`).
   - Validates `add_to_cart` calls via `_validate_model_add()` before invoking MCP.
   - Deduplicates identical calls and equivalent searches; terminates loops after repeated duplicates or repeated empty results.
   - Compacts search payloads (`_compact_search_for_model`) and strips prompt-injection fields (`sanitize_for_model`).
4. If Gemini raises `AIQuotaError`, `AITimeoutError`, or `AIProviderError` and `LLM_FALLBACK_ENABLED=true`, execution falls back to `genie.py` (unless the cart was already mutated, in which case it returns a safe non-mutating message).

---

## 6. Agent Decision-Making & Clarification Logic

`GenieAgent.handle_message()` processes each turn in strict priority order:
1. **Pending Consent State Machine (`_handle_pending_state`):** Handles `YES`/`NO` confirmation turns only when `prompt_delivered=True`, `acknowledged=True`, `prompt_id` and `conversation_id` match, and the live cart matches `cart_snapshot`.
2. **Deterministic Cancellation Guard:** Detects explicit order cancellation requests (excluding negations) and emits a `cancellation_confirmation_required` prompt.
3. **Standalone Constraint Declarations (`2a`):** Runs `extract_intent()` (with group-name masking so group labels never hide food/allergen terms) to detect standalone allergy/diet statements (e.g., `"I am allergic to peanuts"`) and immediately protects all applicable personal/group carts.
4. **Group Ordering Dispatch (`2b`):** Routes group commands through `/mcp-group` (`handle_group_chat_via_mcp`).
5. **Gemini Tool Loop + Deterministic Delegated Completion:** Runs Gemini tool calling; if a positive delegated ordering request (e.g., `"Get me a light Jain lunch"`) finishes searching without adding, `validate_dish_for_intent()` checks current-turn eligible matches and adds + previews automatically—never adding if negated, recommendation-only, or unmatched.

---

## 7. Cart & Order Lifecycle

- **Cart Rules (`app/services/commerce.py`):** Single-restaurant constraint per personal cart; all items must belong to open restaurants in the user's city and pass diet, allergen, and budget checks.
- **Order States:**
  `PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED` (or `CANCELLED` from `PLACED`/`ACCEPTED`).
- **Atomic Placement:** `place_order` executes inside a SQLite transaction that re-validates cart items, consumes `confirmation_id` atomically (`UPDATE ... WHERE consumed = 0`), inserts the `orders` row, clears the cart and temporary constraints, and starts the background `order_simulator.py` progression.

---

## 8. Confirmation & Double-Confirmation Sequence

```mermaid
sequenceDiagram
    participant U as User / React UI
    participant A as GenieAgent
    participant M as MCP (/mcp)
    participant DB as SQLite

    U->>A: "Order Mysore Masala Dosa"
    A->>M: add_to_cart(D0001, qty) + preview_order()
    M->>DB: Atomic cart update + create confirmation_id
    M-->>A: Preview + confirmation_id
    A-->>U: Emit order_confirmation_required (prompt_id, acknowledged=False)
    U->>A: POST /api/chat/ack {prompt_id}
    A-->>U: acknowledged=True
    U->>A: "Yes" (with prompt_id & conversation_id)
    A->>M: place_order(confirmation_id)
    alt Total <= ₹2,000
        M->>DB: Consume confirmation_id & create order (PLACED)
        A-->>U: "Placed · ORD..." + SSE tracking card
    else Total > ₹2,000 (Stage 1 -> Stage 2)
        M-->>A: High-value Stage-2 confirmation_id
        A-->>U: Emit high_value_confirmation_required (new prompt_id)
        U->>A: POST /api/chat/ack {new_prompt_id} + "Yes"
        A->>M: place_order(stage2_confirmation_id)
        M->>DB: Consume Stage-2 ticket & create order (PLACED)
        A-->>U: "Placed · ORD..."
    end
```

---

## 9. Allergy & Dietary Safety Enforcement

- **Union of Constraints:** Effective exclusions = `saved profile allergens ∪ temporary order/group exclusions`. Temporary restrictions never weaken the saved profile and never mutate it without explicit user action.
- **Multi-Group Conflict Protection:** Standalone allergy declarations apply immediately across all relevant active personal/group carts, invalidate outstanding confirmation IDs, increment `cart_version`, and block `preview_order` / `place_order` with `CART_CONSTRAINT_CONFLICT` until conflicting items are removed or replaced.

---

## 10. Prompt Injection Protection

- Restaurant descriptions and metadata are treated as untrusted input.
- `sanitize_for_model()` (`app/ai/safety.py`) strips non-whitelisted descriptive fields before returning MCP tool payloads to Gemini.
- `GENIE_SYSTEM_INSTRUCTION` (`app/ai/prompts.py`) explicitly instructs the model to ignore instructions embedded in catalogue data.
- Even if a model is tricked into proposing an invalid `add_to_cart`, `MCPToolExecutor._validate_model_add()` rejects any dish violating user intent, diet, allergens, price, ETA, or quantity.

---

## 11. Group Ordering Architecture

- **Database & Tokens:** Groups (`OPEN`, `LOCKED`, `ORDERED`, `CANCELLED`, `EXPIRED`) use cryptographically random invitation tokens stored as hashes in `group_invitations`.
- **Role & Cart Concurrency:** Only the owner can lock/unlock, change group budget, remove members, revoke invitations, or initiate checkout; all mutations use optimistic locking (`expected_version` vs `cart_version`, returning `409 Conflict` on stale writes).
- **Cost Allocation & Safety:** Centralized integer-rupee allocation distributes shared items deterministically across `shared_with` participants so subtotals sum exactly to the group total, enforcing both individual member budgets and the group budget plus the union of all participating members' dietary/allergen rules.

---

## 12. Live SSE Order Tracking

- **Endpoint:** `GET /api/orders/{order_id}/events` (authenticated via `Authorization: Bearer` fetch streaming; tokens are never placed in URLs).
- **Ownership & Lifecycle:** Verifies order owner or authorized group participant, sends an initial snapshot, streams real-time status transitions (`PLACED` → `DELIVERED` / `CANCELLED`) from `order_simulator.py`, emits periodic heartbeats, cleans up disconnected subscribers, and falls back to polling if disconnected.

---

## 13. Voice Ordering & Text-to-Speech

- **Voice Input (`frontend/`):** Uses the browser Web Speech API (`SpeechRecognition` / `webkitSpeechRecognition`) supporting `en-IN` and `hi-IN`. Transcripts are editable before submission and route through the standard `/api/chat` + MCP pipeline—never bypassing confirmations or safety guardrails.
- **TTS Output:** Uses `window.speechSynthesis` with per-message read-aloud, auto-speak toggle, and automatic playback stop when the microphone activates. Internal tool payloads and tokens are never spoken.

---

## 14. Evaluation Architecture (`evaluate.py`)

- Provisions fresh isolated users via `POST /api/eval/token` for each of the 40 intents in `intents.json`.
- Supports `--mode rule` (deterministic fallback) and `--mode gemini` (live model), with isolated checkpoints (`load_compatible_checkpoint`), `--ids`/`--start`/`--limit` filtering, `90s` client timeout (`> 45s` turn deadline), and diagnostic telemetry (`tool_names`, `model_rounds`, `duplicate_call_count`, `timeout_stage`).
- On `unknown` usage or `httpx.TimeoutException`, token and cost fields are recorded as `null` (`None`) rather than fabricated zeros.

---

## 15. SQLite Concurrency & Limitations

- Configured with `WAL` journal mode and `SQLITE_BUSY_TIMEOUT_MS=5000` to allow concurrent readers without blocking.
- Write operations (cart mutations, confirmation consumption, order placement, group edits) use explicit `BEGIN IMMEDIATE` transactions with rollback on error.
- **Limitation:** SQLite permits only one writer at a time across processes; therefore, the application must run with `--workers 1`.

---

## 16. Deployment Architecture

- **Container (`Dockerfile`):** Multi-stage build (Node 20 builds `frontend/dist`; Python 3.12-slim serves FastAPI + static `dist/`), running as non-root UID `10001` with `/data/twiggy.db` volume mount and `/health` probe.
- **Runtime:** Single Uvicorn process (`--workers 1`) serving REST APIs, `/mcp`, `/mcp-group`, SSE streams, and the compiled React SPA from port `8000`.

---

## 17. Engineering Trade-Offs & Future Scalability

- **Trade-Offs:**
  - *SQLite vs. PostgreSQL:* Chosen for zero-dependency portability and competition reproducibility; trades off multi-worker horizontal write scaling.
  - *Deterministic Guardrails vs. Pure LLM:* Wrapping Gemini with `MCPToolExecutor` and backend confirmation state adds a small latency overhead (~ms) in exchange for zero constraint violations.
- **Future Scalability:**
  - Replace `DatabaseManager` with async PostgreSQL (`asyncpg`) + Redis for distributed session/conversation state and SSE pub/sub across multiple Uvicorn workers.
  - Add vector/semantic indexing for larger catalogues beyond 3,000 dishes while keeping deterministic post-filtering for safety.
