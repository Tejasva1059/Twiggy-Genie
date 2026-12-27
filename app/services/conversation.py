"""Persistent multi-conversation management and per-(uid, conversation_id) state isolation."""
import asyncio
import json
import secrets
import time
from collections import OrderedDict
from fastapi import HTTPException
from app.core.config import settings
from app.database.db import db_manager
from app.models.domain import (
    ChatMessageItem,
    ConversationInfo,
    ConversationListResponse,
    ConversationMessagesResponse,
    ConversationUpdate,
)


class ConversationStore:
    """Persists per-conversation metadata/messages in SQLite and keeps ephemeral consent/tickets in memory."""

    def __init__(self):
        self._ephemeral: OrderedDict[tuple[int, str], tuple[dict, float]] = OrderedDict()
        self._locks: OrderedDict[tuple[int, str], asyncio.Lock] = OrderedDict()

    def get_lock(self, uid: int, conversation_id: str | None = None) -> asyncio.Lock:
        key = (uid, conversation_id or "__default__")
        self._prune_locks()
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        else:
            self._locks.move_to_end(key)
        return lock

    def _prune_locks(self) -> None:
        max_size = settings.max_conversation_cache
        while len(self._locks) > max_size:
            oldest_key, lock = next(iter(self._locks.items()))
            if lock.locked():
                break
            self._locks.pop(oldest_key, None)

    def _prune_ephemeral(self, now: float) -> None:
        expired = [k for k, (_, exp) in self._ephemeral.items() if exp <= now]
        for k in expired:
            self._ephemeral.pop(k, None)
        max_size = settings.max_conversation_cache
        while len(self._ephemeral) > max_size:
            self._ephemeral.popitem(last=False)

    def create_conversation(self, uid: int, title: str = "New conversation") -> ConversationInfo:
        conv_id = "conv_" + secrets.token_urlsafe(12)
        now = time.time()
        with db_manager.transaction() as conn:
            conn.execute(
                """
                INSERT INTO chat_sessions(id, uid, title, status, context_json, created_at, updated_at, last_activity_at)
                VALUES(?, ?, ?, 'active', '{}', ?, ?, ?)
                """,
                (conv_id, uid, title, now, now, now),
            )
        return ConversationInfo(
            conversation_id=conv_id,
            title=title,
            status="active",
            created_at=now,
            updated_at=now,
            last_activity_at=now,
            context={},
        )

    def get_conversation(self, uid: int, conversation_id: str) -> ConversationInfo:
        row = db_manager.fetchone(
            "SELECT * FROM chat_sessions WHERE id=? AND uid=?", conversation_id, uid
        )
        if not row:
            raise HTTPException(404, "Conversation not found")
        return ConversationInfo(
            conversation_id=row["id"],
            title=row["title"],
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            last_activity_at=row["last_activity_at"],
            context=json.loads(row["context_json"] or "{}"),
        )

    def ensure_conversation(self, uid: int, conversation_id: str | None) -> str:
        if conversation_id:
            self.get_conversation(uid, conversation_id)
            return conversation_id
        return self.create_conversation(uid).conversation_id

    def list_conversations(self, uid: int, limit: int = 20, offset: int = 0) -> ConversationListResponse:
        total = int(
            db_manager.fetchone("SELECT COUNT(*) AS c FROM chat_sessions WHERE uid=?", uid)["c"]
        )
        rows = db_manager.fetchall(
            "SELECT * FROM chat_sessions WHERE uid=? ORDER BY last_activity_at DESC LIMIT ? OFFSET ?",
            uid,
            limit,
            offset,
        )
        return ConversationListResponse(
            conversations=[
                ConversationInfo(
                    conversation_id=r["id"],
                    title=r["title"],
                    status=r["status"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                    last_activity_at=r["last_activity_at"],
                    context=json.loads(r["context_json"] or "{}"),
                )
                for r in rows
            ],
            total_count=total,
            limit=limit,
            offset=offset,
        )

    def update_conversation(
        self, uid: int, conversation_id: str, patch: ConversationUpdate
    ) -> ConversationInfo:
        with db_manager.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM chat_sessions WHERE id=? AND uid=?", (conversation_id, uid)
            ).fetchone()
            if not row:
                raise HTTPException(404, "Conversation not found")
            new_title = patch.title if patch.title is not None else row["title"]
            new_status = patch.status if patch.status is not None else row["status"]
            now = time.time()
            conn.execute(
                "UPDATE chat_sessions SET title=?, status=?, updated_at=? WHERE id=? AND uid=?",
                (new_title, new_status, now, conversation_id, uid),
            )
        return self.get_conversation(uid, conversation_id)

    def delete_conversation(self, uid: int, conversation_id: str) -> dict:
        with db_manager.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM chat_sessions WHERE id=? AND uid=?", (conversation_id, uid)
            )
            if cur.rowcount == 0:
                raise HTTPException(404, "Conversation not found")
        self._ephemeral.pop((uid, conversation_id), None)
        return {"deleted": True, "conversation_id": conversation_id}

    def list_messages(
        self, uid: int, conversation_id: str, limit: int = 50, offset: int = 0
    ) -> ConversationMessagesResponse:
        self.get_conversation(uid, conversation_id)
        total = int(
            db_manager.fetchone(
                "SELECT COUNT(*) AS c FROM chat_messages WHERE conversation_id=? AND uid=?",
                conversation_id,
                uid,
            )["c"]
        )
        rows = db_manager.fetchall(
            "SELECT * FROM chat_messages WHERE conversation_id=? AND uid=? ORDER BY id ASC LIMIT ? OFFSET ?",
            conversation_id,
            uid,
            limit,
            offset,
        )
        return ConversationMessagesResponse(
            conversation_id=conversation_id,
            messages=[
                ChatMessageItem(
                    id=r["id"],
                    role=r["role"],
                    content=r["content"],
                    created_at=r["created_at"],
                    metadata=json.loads(r["metadata_json"] or "{}")
                    if "metadata_json" in r.keys() and r["metadata_json"]
                    else {},
                )
                for r in rows
            ],
            total_count=total,
            limit=limit,
            offset=offset,
        )

    def append_message(
        self,
        uid: int,
        conversation_id: str,
        role: str,
        content: str,
        metadata: dict | None = None,
    ) -> None:
        now = time.time()
        meta_json = json.dumps(metadata or {})
        with db_manager.transaction() as conn:
            conn.execute(
                "INSERT INTO chat_messages(conversation_id, uid, role, content, created_at, metadata_json) VALUES(?,?,?,?,?,?)",
                (conversation_id, uid, role, content[:2000], now, meta_json),
            )
            conn.execute(
                "UPDATE chat_sessions SET last_activity_at=?, updated_at=? WHERE id=? AND uid=?",
                (now, now, conversation_id, uid),
            )

    def load_state(self, uid: int, conversation_id: str) -> dict:
        now = time.time()
        self._prune_ephemeral(now)
        state: dict = {"conversation_id": conversation_id}

        row = db_manager.fetchone(
            "SELECT context_json FROM chat_sessions WHERE id=? AND uid=?",
            conversation_id,
            uid,
        )
        if row:
            try:
                state.update(json.loads(row["context_json"] or "{}"))
            except json.JSONDecodeError:
                pass

        eph = self._ephemeral.get((uid, conversation_id))
        if eph and eph[1] > now:
            state.update(eph[0])
            self._ephemeral.move_to_end((uid, conversation_id))
        return state

    def save_state(self, uid: int, conversation_id: str, state: dict) -> None:
        now = time.time()
        expires_at = now + settings.conversation_ttl_seconds
        persisted = {
            k: v
            for k, v in state.items()
            if k not in ("ticket", "budget_approval_id", "pending_consent")
        }
        ephemeral = {
            k: state[k]
            for k in ("ticket", "budget_approval_id", "pending_consent")
            if k in state
        }

        with db_manager.transaction() as conn:
            conn.execute(
                "UPDATE chat_sessions SET context_json=?, updated_at=?, last_activity_at=? WHERE id=? AND uid=?",
                (json.dumps(persisted), now, now, conversation_id, uid),
            )

        key = (uid, conversation_id)
        if ephemeral:
            self._ephemeral[key] = (ephemeral, expires_at)
            self._ephemeral.move_to_end(key)
        else:
            self._ephemeral.pop(key, None)
        self._prune_ephemeral(now)


conversation_store = ConversationStore()
