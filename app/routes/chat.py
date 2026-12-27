"""Streaming chat endpoint and confirmation delivery acknowledgement endpoint."""
import asyncio
import json
import ssl
import time
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from app.ai.agent import GenieAgent
from app.ai.response_formatter import format_event
from app.core.config import settings
from app.core.logging import logger
from app.models.domain import AckPromptRequest, AckPromptResponse, Message
from app.services.commerce import uid, view_cart
from app.services.conversation import conversation_store
from app.services.profile import load_profile

router = APIRouter(tags=["chat"])
_SSL_CONTEXT = ssl.create_default_context()
_agent = GenieAgent()


@router.post("/api/chat/ack", response_model=AckPromptResponse)
async def ack_prompt(body: AckPromptRequest):
    """Acknowledge client rendering of a confirmation prompt (not consent to execute)."""
    user_id = uid.get()
    if not body.conversation_id:
        raise HTTPException(400, "conversation_id is required")
    async with conversation_store.get_lock(user_id, body.conversation_id):
        state = conversation_store.load_state(user_id, body.conversation_id)
        consent = state.get("pending_consent")
        if not consent or consent.get("consumed"):
            raise HTTPException(400, "No pending confirmation prompt")
        if consent.get("uid") != user_id:
            raise HTTPException(403, "Forbidden")
        if consent.get("conversation_id") != body.conversation_id:
            raise HTTPException(400, "Conversation mismatch")
        if consent.get("prompt_id") != body.prompt_id:
            raise HTTPException(400, "Invalid prompt_id")
        if not consent.get("prompt_delivered"):
            raise HTTPException(400, "Prompt delivery was not completed")
        if consent.get("expires_at", 0) <= time.time():
            state.pop("pending_consent", None)
            conversation_store.save_state(user_id, body.conversation_id, state)
            raise HTTPException(400, "Confirmation prompt has expired")

        if consent.get("action_type") in ("ORDER_CONFIRMATION", "HIGH_VALUE_CONFIRMATION"):
            current_cart = await view_cart()
            if current_cart.quantities != consent.get("cart_snapshot", {}):
                state.pop("pending_consent", None)
                conversation_store.save_state(user_id, body.conversation_id, state)
                raise HTTPException(409, "Cart changed since preview")

        consent["acknowledged"] = True
        consent["acknowledged_at"] = time.time()
        conversation_store.save_state(user_id, body.conversation_id, state)
        return AckPromptResponse(
            acknowledged=True,
            prompt_id=body.prompt_id,
            action_type=consent["action_type"],
            expires_at=consent["expires_at"],
        )


@router.post("/api/chat")
async def chat(body: Message, request: Request):
    user_id = uid.get()
    auth_header = request.headers["authorization"]
    transport = getattr(request.app.state, "mcp_transport", None)
    conv_id = conversation_store.ensure_conversation(user_id, body.conversation_id)

    async def stream():
        queue: asyncio.Queue = asyncio.Queue()
        delivered_reply = False
        working_state: dict | None = None
        turn_order_id: list[str] = []

        def emit(kind: str, payload) -> None:
            if kind == "order_placed" and isinstance(payload, dict) and payload.get("order_id"):
                turn_order_id.append(str(payload["order_id"]))
            queue.put_nowait(format_event(kind, payload))

        async def run():
            nonlocal working_state
            async with conversation_store.get_lock(user_id, conv_id):
                try:
                    queue.put_nowait({"conversation_id": conv_id})
                    state = conversation_store.load_state(user_id, conv_id)
                    working_state = state
                    profile = load_profile(user_id)
                    conversation_store.append_message(user_id, conv_id, "user", body.text.strip())
                    async with httpx.AsyncClient(
                        trust_env=False,
                        verify=_SSL_CONTEXT,
                        transport=transport,
                        headers={"Authorization": auth_header},
                    ) as req_http:
                        async with streamable_http_client(
                            settings.mcp_url,
                            http_client=req_http,
                        ) as (r, w, _):
                            async with ClientSession(r, w) as client:
                                await client.initialize()
                                try:
                                    from app.services.group_orders import is_group_chat_intent

                                    if is_group_chat_intent(body.text.strip()):
                                        group_mcp_url = settings.mcp_url.rsplit("/", 1)[0] + "/mcp-group"
                                        async with streamable_http_client(
                                            group_mcp_url,
                                            http_client=req_http,
                                        ) as (gr, gw, _):
                                            async with ClientSession(gr, gw) as g_client:
                                                await g_client.initialize()
                                                reply, usage = await _agent.handle_message(
                                                    body.text.strip(),
                                                    state,
                                                    client,
                                                    profile,
                                                    emit,
                                                    user_id=user_id,
                                                    prompt_id=body.prompt_id,
                                                    conversation_id=conv_id,
                                                    group_mcp_session=g_client,
                                                )
                                    else:
                                        reply, usage = await _agent.handle_message(
                                            body.text.strip(),
                                            state,
                                            client,
                                            profile,
                                            emit,
                                            user_id=user_id,
                                            prompt_id=body.prompt_id,
                                            conversation_id=conv_id,
                                        )
                                except ValueError as e:
                                    reply = str(e)
                                    usage = None
                                msg_meta = {"order_id": turn_order_id[-1]} if turn_order_id else None
                                conversation_store.append_message(
                                    user_id, conv_id, "assistant", reply, metadata=msg_meta
                                )
                                queue.put_nowait({"reply": reply})
                                if usage is not None:
                                    queue.put_nowait({"usage": usage.to_dict()})
                                queue.put_nowait({"done": True})
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.error("Chat stream error: %s", type(exc).__name__)
                    queue.put_nowait(
                        {"reply": "Connection failed. Check your cart before retrying."}
                    )
                finally:
                    queue.put_nowait(None)

        task = asyncio.create_task(run())
        try:
            while (item := await queue.get()) is not None:
                yield json.dumps(item) + "\n"
                if "reply" in item:
                    delivered_reply = True
            await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if working_state is not None:
                if delivered_reply:
                    if isinstance(working_state.get("pending_consent"), dict):
                        working_state["pending_consent"]["prompt_delivered"] = True
                else:
                    working_state.pop("pending_consent", None)
                conversation_store.save_state(user_id, conv_id, working_state)

    return StreamingResponse(stream(), media_type="application/x-ndjson")
