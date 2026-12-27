"""Persistent conversation management REST endpoints."""
from fastapi import APIRouter, Query
from app.models.domain import (
    ConversationCreate,
    ConversationInfo,
    ConversationListResponse,
    ConversationMessagesResponse,
    ConversationUpdate,
)
from app.services.commerce import uid
from app.services.conversation import conversation_store

router = APIRouter(tags=["conversations"])


@router.post("/api/conversations", response_model=ConversationInfo)
async def create_conversation(body: ConversationCreate = ConversationCreate()):
    return conversation_store.create_conversation(uid.get(), title=body.title)


@router.get("/api/conversations", response_model=ConversationListResponse)
async def list_conversations(
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
):
    return conversation_store.list_conversations(uid.get(), limit=limit, offset=offset)


@router.get("/api/conversations/{conversation_id}", response_model=ConversationInfo)
async def get_conversation(conversation_id: str):
    return conversation_store.get_conversation(uid.get(), conversation_id)


@router.get(
    "/api/conversations/{conversation_id}/messages",
    response_model=ConversationMessagesResponse,
)
async def list_conversation_messages(
    conversation_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    return conversation_store.list_messages(
        uid.get(), conversation_id, limit=limit, offset=offset
    )


@router.patch("/api/conversations/{conversation_id}", response_model=ConversationInfo)
async def update_conversation(conversation_id: str, patch: ConversationUpdate):
    return conversation_store.update_conversation(uid.get(), conversation_id, patch)


@router.delete("/api/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str):
    return conversation_store.delete_conversation(uid.get(), conversation_id)
