"""MCP tool allowlist, schema conversion caching, and state-aware tool filtering."""
from google.genai import types

ALLOWED_MCP_TOOLS = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
)

# Gemini must never independently authorize place_order or unconfirmed cancel_order
MODEL_CALLABLE_TOOLS = ALLOWED_MCP_TOOLS - {"place_order", "cancel_order"}

_SCHEMA_CACHE: dict[str, list[types.FunctionDeclaration]] = {}


def _resolve_schema(schema: dict, defs: dict, omit_props: set[str] | None = None) -> dict:
    if "$ref" in schema:
        ref_name = schema["$ref"].split("/")[-1]
        return _resolve_schema(defs.get(ref_name, {}), defs, omit_props)

    if "anyOf" in schema or "oneOf" in schema:
        variants = schema.get("anyOf") or schema.get("oneOf") or []
        non_null = [v for v in variants if v.get("type") != "null"]
        chosen = _resolve_schema(non_null[0], defs, omit_props) if non_null else {"type": "string"}
        if "description" in schema and "description" not in chosen:
            chosen["description"] = schema["description"]
        return chosen

    out: dict = {}
    t = schema.get("type")
    if t:
        out["type"] = t
    if "description" in schema:
        out["description"] = schema["description"]
    if "enum" in schema:
        out["enum"] = schema["enum"]
    if t == "object" or "properties" in schema:
        out["type"] = "object"
        omit = omit_props or set()
        props = {
            k: _resolve_schema(v, defs)
            for k, v in schema.get("properties", {}).items()
            if k not in omit
        }
        out["properties"] = props
        req = [r for r in schema.get("required", []) if r in props]
        if req:
            out["required"] = req
    elif t == "array" or "items" in schema:
        out["type"] = "array"
        out["items"] = _resolve_schema(schema.get("items", {"type": "string"}), defs)
    elif t in ("integer", "number"):
        for bound in ("minimum", "maximum"):
            if bound in schema:
                out[bound] = schema[bound]
    return out


def mcp_tools_to_gemini_declarations(
    mcp_tools, has_cart_items: bool = True
) -> list[types.FunctionDeclaration]:
    """Convert discovered MCP tools into cached Gemini FunctionDeclarations."""
    cache_key = "|".join(sorted(t.name for t in mcp_tools))
    if cache_key not in _SCHEMA_CACHE:
        decls: list[types.FunctionDeclaration] = []
        for tool in mcp_tools:
            if tool.name not in MODEL_CALLABLE_TOOLS:
                continue
            raw_schema = tool.inputSchema or {"type": "object", "properties": {}}
            defs = raw_schema.get("$defs", {})
            omit = {"budget_approval_id", "clear"} if tool.name == "add_to_cart" else set()
            cleaned = _resolve_schema(raw_schema, defs, omit)
            decls.append(
                types.FunctionDeclaration(
                    name=tool.name,
                    description=tool.description or "",
                    parameters_json_schema=cleaned,
                )
            )
        _SCHEMA_CACHE[cache_key] = decls

    all_decls = _SCHEMA_CACHE[cache_key]
    if not has_cart_items:
        return [d for d in all_decls if d.name != "preview_order"]
    return list(all_decls)
