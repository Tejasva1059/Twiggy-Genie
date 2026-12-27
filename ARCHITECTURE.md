# Architecture

```mermaid
flowchart TD
    UI[Web chat and cart] --> Routes[FastAPI Routes & /api/chat/ack]
    Routes --> Agent[app/ai/GenieAgent + Consent Gate]
    Agent --> Gemini[Google Gemini Streaming]
    Agent --> MCP[Authenticated FastMCP /mcp]
    External[External MCP client] --> MCP
    MCP --> Commerce[app/services/commerce.py]
    Routes --> Commerce
    Commerce --> Guardrails[app/services/guardrails.py]
    Commerce --> DB[(SQLite WAL + BEGIN IMMEDIATE)]
    Commerce --> Catalog[app/services/catalog.py]
    Catalog --> Data[Organiser JSON data]
```

## Phase 5C Confirmation Delivery Protocol

- `agent.py` emits an opaque `prompt_id` with `prompt_delivered=False` and `acknowledged=False`.
- `app/routes/chat.py` sets `prompt_delivered=True` only after `yield`ing the `"reply"` event without client disconnect, cancelling background tasks cleanly on abort.
- `index.html` calls `POST /api/chat/ack` after rendering the confirmation summary.
- Explicit `"yes"` requires `prompt_delivered=True`, `acknowledged=True`, matching `uid`/`conversation_id`/`prompt_id`, unexpired TTL, and an unchanged live cart snapshot.
## Phase 6 Conversational Intelligence, Memory & Isolation

- **Multi-Conversation Persistence (Migration v7):** `chat_sessions` and `chat_messages` in SQLite, exposed via `/api/conversations`, with per-`(user_id, conversation_id)` state isolation and strict `prompt_id` + `conversation_id` requirements on all confirmation actions and `POST /api/chat/ack`.
- **Long-Term Preferences & Recommendations:** `user_preferences` table (`/api/preferences`), non-cancelled historical derivation, `view_cart(include_history=True)`, and `app/services/recommendations.py` (`Asia/Kolkata` IST meal periods with fixed UTC+05:30 fallback).
- **Atomic Multi-Item Ordering & Hinglish Safety:** `add_to_cart(items=[...])` validates and commits multi-item batches atomically, while `app/ai/safety.py` detects `en`/`hinglish`/`hi` and blocks Hinglish/Devanagari negations and conditionals from triggering order placement.
## Phase 7 React Frontend & Serving

- **Frontend (`frontend/`):** React 18 + TypeScript + Vite + Tailwind CSS three-column conversational UI (`AuthView`, `ConversationSidebar`, `ToolTrace`, `DishCard`, `ConfirmationCard`, `CartSidebar`, `OrdersModal`, `SettingsModal`) with mobile drawers and account-switch state reset.
- **FastAPI Serving (`main.py`, `app/middleware/auth.py`):** Serves built `frontend/dist/index.html` at `/` and mounts `/assets` (allowing `GET /assets/*` without Bearer auth while keeping `/api/*` and `/mcp` strictly protected).
- Deploy with `--workers 1`.
