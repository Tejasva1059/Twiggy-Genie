# MCP Inspector & Remote Client Setup

## 1. Generate a Per-User Bearer Token

```sh
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

## 2. MCP Inspector (Streamable HTTP)

1. Start the server: `python -m uvicorn main:app --port 8000 --workers 1`
2. Launch MCP Inspector (`npx @modelcontextprotocol/inspector`).
3. Select **Transport Type:** `Streamable HTTP`.
4. **URL:** `http://127.0.0.1:8000/mcp`
5. **Custom Header:** `Authorization: Bearer <token>`
6. Click **Connect** → **List Tools** (verifies all 8 tools).

## 3. Cursor / Remote HTTPS Clients

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "https://<PUBLIC_HOST>/mcp",
      "headers": {
        "Authorization": "Bearer <token>"
      }
    }
  }
}
```

Set `PUBLIC_HOST=<your-domain>` in `.env` so DNS rebinding protection (`TransportSecuritySettings`) allows your reverse-proxied host and origin.
