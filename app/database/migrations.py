"""Versioned, non-destructive SQLite schema migrations."""
from app.database.db import DatabaseManager


def _column_exists(conn, table: str, column: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)


def _migrate_v1(conn) -> None:
    """Base schema compatible with Phase 1 databases."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY,
            email TEXT UNIQUE,
            salt TEXT,
            pw TEXT,
            profile TEXT,
            cart TEXT DEFAULT '{}',
            ticket TEXT,
            expiry REAL,
            stage INTEGER
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sessions(
            hash TEXT PRIMARY KEY,
            uid INTEGER,
            expiry REAL,
            FOREIGN KEY(uid) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS orders(
            id TEXT PRIMARY KEY,
            uid INTEGER,
            cart TEXT,
            created REAL,
            cancelled INTEGER DEFAULT 0,
            FOREIGN KEY(uid) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )


def _migrate_v2(conn) -> None:
    """Add bounded conversation state table and confirmation profile hash column."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS conversations(
            uid INTEGER PRIMARY KEY,
            state TEXT NOT NULL DEFAULT '{}',
            updated_at REAL NOT NULL,
            expires_at REAL NOT NULL,
            FOREIGN KEY(uid) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    if not _column_exists(conn, "users", "updated_at"):
        conn.execute("ALTER TABLE users ADD COLUMN updated_at REAL")


def _migrate_v3(conn) -> None:
    """Add performance and cleanup indexes."""
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_uid ON sessions(uid)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expiry)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_uid_created ON orders(uid, created)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_conversations_expires ON conversations(expires_at)")


def _migrate_v4(conn) -> None:
    """Add temporary budget override and allergen exclusion columns for Phase 3."""
    if not _column_exists(conn, "users", "temp_budget_limit"):
        conn.execute("ALTER TABLE users ADD COLUMN temp_budget_limit INTEGER")
    if not _column_exists(conn, "users", "temp_budget_expiry"):
        conn.execute("ALTER TABLE users ADD COLUMN temp_budget_expiry REAL")
    if not _column_exists(conn, "users", "temp_allergens"):
        conn.execute("ALTER TABLE users ADD COLUMN temp_allergens TEXT DEFAULT '[]'")
    if not _column_exists(conn, "orders", "address"):
        conn.execute("ALTER TABLE orders ADD COLUMN address TEXT")
    if not _column_exists(conn, "orders", "eta"):
        conn.execute("ALTER TABLE orders ADD COLUMN eta INTEGER")


def _migrate_v5(conn) -> None:
    """Add order-level temp diet/spending limits, cart_had_items, and two-step budget proposal columns."""
    cols = [
        ("users", "temp_diet", "TEXT"),
        ("users", "temp_max_total", "INTEGER"),
        ("users", "cart_had_items", "INTEGER DEFAULT 0"),
        ("users", "budget_proposal_hash", "TEXT"),
        ("users", "budget_proposal_state", "TEXT"),
        ("users", "budget_proposal_expiry", "REAL"),
        ("users", "budget_proposal_amount", "INTEGER"),
    ]
    for tbl, col, typ in cols:
        if not _column_exists(conn, tbl, col):
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {typ}")


def _migrate_v6(conn) -> None:
    """Add approved_cart_snapshot column for item-specific budget approval scoping."""
    if not _column_exists(conn, "users", "approved_cart_snapshot"):
        conn.execute("ALTER TABLE users ADD COLUMN approved_cart_snapshot TEXT")


def _migrate_v7(conn) -> None:
    """Add persistent multi-conversation tables, messages, and long-term user preferences."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_sessions(
            id TEXT PRIMARY KEY,
            uid INTEGER NOT NULL,
            title TEXT NOT NULL DEFAULT 'New conversation',
            status TEXT NOT NULL DEFAULT 'active',
            context_json TEXT NOT NULL DEFAULT '{}',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            last_activity_at REAL NOT NULL,
            FOREIGN KEY(uid) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            uid INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at REAL NOT NULL,
            FOREIGN KEY(conversation_id) REFERENCES chat_sessions(id) ON DELETE CASCADE,
            FOREIGN KEY(uid) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_preferences(
            uid INTEGER PRIMARY KEY,
            favourite_cuisines TEXT NOT NULL DEFAULT '[]',
            favourite_dishes TEXT NOT NULL DEFAULT '[]',
            favourite_restaurants TEXT NOT NULL DEFAULT '[]',
            preferred_spice INTEGER,
            min_budget INTEGER,
            max_budget INTEGER,
            preferred_max_eta INTEGER,
            preferred_language TEXT NOT NULL DEFAULT 'en',
            personalization_enabled INTEGER NOT NULL DEFAULT 1,
            updated_at REAL NOT NULL,
            FOREIGN KEY(uid) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_sessions_uid ON chat_sessions(uid, last_activity_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_messages_conv ON chat_messages(conversation_id, id)")


def _migrate_v8(conn) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(user_preferences)").fetchall()}
    if "derived_cleared_at" not in cols:
        conn.execute("ALTER TABLE user_preferences ADD COLUMN derived_cleared_at REAL")


def _migrate_v9(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS group_orders(
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            owner_uid INTEGER NOT NULL,
            restaurant_id TEXT,
            city TEXT NOT NULL,
            group_budget INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN',
            cart_version INTEGER NOT NULL DEFAULT 1,
            confirmation_id TEXT,
            confirmation_stage INTEGER NOT NULL DEFAULT 0,
            confirmation_expiry REAL,
            confirmation_cart_hash TEXT,
            order_id TEXT,
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            FOREIGN KEY(owner_uid) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS group_members(
            group_id TEXT NOT NULL,
            uid INTEGER NOT NULL,
            role TEXT NOT NULL DEFAULT 'member',
            display_name TEXT NOT NULL,
            joined_at REAL NOT NULL,
            PRIMARY KEY(group_id, uid),
            FOREIGN KEY(group_id) REFERENCES group_orders(id) ON DELETE CASCADE,
            FOREIGN KEY(uid) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS group_invitations(
            id TEXT PRIMARY KEY,
            group_id TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            created_by INTEGER NOT NULL,
            max_participants INTEGER NOT NULL DEFAULT 10,
            revoked INTEGER NOT NULL DEFAULT 0,
            expires_at REAL NOT NULL,
            created_at REAL NOT NULL,
            FOREIGN KEY(group_id) REFERENCES group_orders(id) ON DELETE CASCADE,
            FOREIGN KEY(created_by) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS group_cart_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id TEXT NOT NULL,
            dish_id TEXT NOT NULL,
            intended_uid INTEGER NOT NULL,
            added_by_uid INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            is_shared INTEGER NOT NULL DEFAULT 0,
            shared_with TEXT NOT NULL DEFAULT '[]',
            updated_at REAL NOT NULL,
            UNIQUE(group_id, dish_id, intended_uid, is_shared),
            FOREIGN KEY(group_id) REFERENCES group_orders(id) ON DELETE CASCADE,
            FOREIGN KEY(intended_uid) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(added_by_uid) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS group_activity(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id TEXT NOT NULL,
            actor_uid INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            summary TEXT NOT NULL,
            created_at REAL NOT NULL,
            FOREIGN KEY(group_id) REFERENCES group_orders(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_group_members_uid ON group_members(uid)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_group_cart_group ON group_cart_items(group_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_group_activity_group ON group_activity(group_id, id)")



def _migrate_v10(conn) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(chat_messages)").fetchall()}
    if "metadata_json" not in cols:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'")


def _migrate_v11(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS group_member_constraints(
            group_id TEXT NOT NULL,
            uid INTEGER NOT NULL,
            extra_allergens TEXT NOT NULL DEFAULT '[]',
            extra_diet TEXT,
            max_total_limit INTEGER,
            max_eta INTEGER,
            updated_at REAL NOT NULL,
            PRIMARY KEY(group_id, uid),
            FOREIGN KEY(group_id) REFERENCES group_orders(id) ON DELETE CASCADE,
            FOREIGN KEY(uid) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )


MIGRATIONS: list[tuple[int, str, callable]] = [
    (1, "base_schema", _migrate_v1),
    (2, "conversations_and_user_updated_at", _migrate_v2),
    (3, "performance_indexes", _migrate_v3),
    (4, "budget_overrides_and_order_snapshot_fields", _migrate_v4),
    (5, "order_constraints_and_two_step_budget_proposals", _migrate_v5),
    (6, "approved_cart_snapshot", _migrate_v6),
    (7, "multi_conversation_and_preferences", _migrate_v7),
    (8, "preferences_derived_cleared_at", _migrate_v8),
    (9, "group_ordering_and_shared_cart", _migrate_v9),
    (10, "chat_message_metadata", _migrate_v10),
    (11, "group_member_constraints", _migrate_v11),
]


def run_migrations(manager: DatabaseManager) -> list[int]:
    """Apply all pending migrations non-destructively and return applied version numbers."""
    applied_now: list[int] = []
    with manager.transaction() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations(
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at REAL NOT NULL DEFAULT (strftime('%s', 'now'))
            )
            """
        )
        existing = {
            r["version"]
            for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
        }
        for version, name, fn in MIGRATIONS:
            if version not in existing:
                fn(conn)
                conn.execute(
                    "INSERT INTO schema_migrations(version, name) VALUES(?, ?)",
                    (version, name),
                )
                applied_now.append(version)
    return applied_now
