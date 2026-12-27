"""Secure Group Ordering, shared cart guardrails, atomic checkout, and SSE pub/sub."""
import asyncio
import json
import secrets
import time
from typing import Any

from app.core.config import settings
from app.core.errors import CommerceError
from app.core.security import digest
from app.database.db import db_manager
from app.models.domain import Cart, Profile
from app.models.group import (
    GroupActivityView,
    GroupCartItemRequest,
    GroupCartItemView,
    GroupCheckoutPreview,
    GroupCreateRequest,
    GroupInviteCreateRequest,
    GroupInviteView,
    GroupMemberView,
    GroupOrderView,
    GroupPlaceOrderResponse,
)
from app.services.catalog import catalog, is_dish_safe, restaurants, with_eta
from app.services.guardrails import parse_exclusions

_subscribers: dict[str, set[asyncio.Queue]] = {}


def subscribe_group(group_id: str) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=50)
    _subscribers.setdefault(group_id, set()).add(q)
    return q


def unsubscribe_group(group_id: str, q: asyncio.Queue) -> None:
    subs = _subscribers.get(group_id)
    if subs:
        subs.discard(q)
        if not subs:
            _subscribers.pop(group_id, None)


def _publish(group_id: str, event_type: str, summary: str = "") -> None:
    subs = _subscribers.get(group_id)
    if not subs:
        return
    msg = {"event": event_type, "group_id": group_id, "summary": summary, "ts": time.time()}
    for q in list(subs):
        try:
            q.put_nowait(msg)
        except asyncio.QueueFull:
            pass


def _member_label(uid: int, email: str | None) -> str:
    if email and "@" in email:
        return email.split("@", 1)[0][:24]
    return f"Member #{uid}"


def _log_activity(conn, group_id: str, actor_uid: int, event_type: str, summary: str) -> None:
    conn.execute(
        "INSERT INTO group_activity(group_id, actor_uid, event_type, summary, created_at) VALUES(?,?,?,?,?)",
        (group_id, actor_uid, event_type, summary, time.time()),
    )


def _invalidate_group_confirmation(conn, group_id: str) -> None:
    conn.execute(
        """
        UPDATE group_orders
        SET confirmation_id=NULL, confirmation_stage=0, confirmation_expiry=NULL, confirmation_cart_hash=NULL
        WHERE id=?
        """,
        (group_id,),
    )


def _sync_expiry(conn, group_row) -> str:
    status = group_row["status"]
    if status in ("OPEN", "LOCKED") and time.time() > group_row["expires_at"]:
        conn.execute(
            "UPDATE group_orders SET status='EXPIRED', updated_at=? WHERE id=?",
            (time.time(), group_row["id"]),
        )
        return "EXPIRED"
    return status


def _load_group_or_404(conn, group_id: str):
    row = conn.execute("SELECT * FROM group_orders WHERE id=?", (group_id,)).fetchone()
    if not row:
        raise CommerceError("GROUP_NOT_FOUND", f"Group '{group_id}' not found", status_code=404)
    return row


def _require_member(conn, group_id: str, user_id: int) -> None:
    m = conn.execute(
        "SELECT 1 FROM group_members WHERE group_id=? AND uid=?", (group_id, user_id)
    ).fetchone()
    if not m:
        raise CommerceError("FORBIDDEN", "You are not a participant of this group order", status_code=403)


def _require_owner(group_row, user_id: int) -> None:
    if int(group_row["owner_uid"]) != int(user_id):
        raise CommerceError("FORBIDDEN", "Only the group owner can perform this action", status_code=403)


def is_group_member(user_id: int, group_id: str) -> bool:
    row = db_manager.fetchone(
        "SELECT 1 FROM group_members WHERE group_id=? AND uid=?", group_id, user_id
    )
    return bool(row)


def _cart_hash(group_id: str, cart_version: int, rows: list[Any], total: int) -> str:
    payload = "|".join(
        f"{r['dish_id']}:{r['intended_uid']}:{r['quantity']}:{r['is_shared']}:{r['shared_with']}" for r in rows
    )
    return digest(f"{group_id}|{cart_version}|{total}|{payload}")


def allocate_group_costs(
    item_rows: list[dict[str, Any]],
    member_uids: list[int],
    owner_profile: Profile,
) -> tuple[int, dict[int, int], list[dict[str, Any]], int]:
    """Centralized deterministic integer rupee allocation across personal and shared items."""
    subtotals: dict[int, int] = {int(u): 0 for u in member_uids}
    total = 0
    max_eta = 0
    computed_items: list[dict[str, Any]] = []

    for r in item_rows:
        d = catalog.get(r["dish_id"])
        if not d:
            continue
        d_eta = with_eta(d, owner_profile)
        qty = int(r["quantity"])
        line_total = d.price * qty
        total += line_total
        max_eta = max(max_eta, d_eta.eta)
        int_uid = int(r["intended_uid"])
        is_shared = bool(r["is_shared"])
        raw_sw = r["shared_with"]
        shared_with = sorted(
            {int(x) for x in (json.loads(raw_sw or "[]") if isinstance(raw_sw, str) else (raw_sw or []))}
        )

        if is_shared and shared_with:
            share_count = len(shared_with)
            per_person = line_total // share_count
            rem = line_total % share_count
            for idx, suid in enumerate(shared_with):
                subtotals[suid] = subtotals.get(suid, 0) + per_person + (1 if idx < rem else 0)
        else:
            subtotals[int_uid] = subtotals.get(int_uid, 0) + line_total

        computed_items.append(
            {
                "id": int(r["id"]) if r.get("id") is not None else 0,
                "dish": d,
                "qty": qty,
                "line_total": line_total,
                "intended_uid": int_uid,
                "is_shared": is_shared,
                "shared_with": shared_with,
            }
        )
    return total, subtotals, computed_items, max_eta


def _build_group_view(conn, group_id: str, viewer_uid: int) -> GroupOrderView:
    grp = _load_group_or_404(conn, group_id)
    _require_member(conn, group_id, viewer_uid)
    status = _sync_expiry(conn, grp)
    is_owner = int(grp["owner_uid"]) == int(viewer_uid)

    owner_row = conn.execute("SELECT profile FROM users WHERE id=?", (grp["owner_uid"],)).fetchone()
    owner_profile = Profile.model_validate_json(owner_row["profile"]) if owner_row else Profile()

    member_rows = conn.execute(
        "SELECT uid, display_name, role, joined_at FROM group_members WHERE group_id=? ORDER BY joined_at ASC",
        (group_id,),
    ).fetchall()
    member_names = {int(r["uid"]): r["display_name"] for r in member_rows}
    member_uids = [int(r["uid"]) for r in member_rows]

    item_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM group_cart_items WHERE group_id=? ORDER BY id ASC", (group_id,)
        ).fetchall()
    ]
    total, subtotals, computed, max_eta = allocate_group_costs(item_rows, member_uids, owner_profile)
    items_view: list[GroupCartItemView] = [
        GroupCartItemView(
            id=ci["id"],
            dish_id=ci["dish"].dish_id,
            name=ci["dish"].name,
            price=ci["dish"].price,
            diet=ci["dish"].diet,
            jain_friendly=ci["dish"].jain_friendly,
            spice=ci["dish"].spice,
            allergens=ci["dish"].allergens,
            quantity=ci["qty"],
            line_total=ci["line_total"],
            intended_uid=ci["intended_uid"],
            intended_name=member_names.get(ci["intended_uid"], f"Member #{ci['intended_uid']}"),
            is_shared=ci["is_shared"],
            shared_with=ci["shared_with"],
        )
        for ci in computed
    ]

    members_view = [
        GroupMemberView(
            uid=int(r["uid"]),
            display_name=r["display_name"],
            role=r["role"],
            joined_at=float(r["joined_at"]),
            subtotal=subtotals.get(int(r["uid"]), 0),
        )
        for r in member_rows
    ]

    invites_view: list[GroupInviteView] = []
    if is_owner:
        inv_rows = conn.execute(
            "SELECT id, max_participants, revoked, expires_at, created_at FROM group_invitations WHERE group_id=? ORDER BY created_at DESC",
            (group_id,),
        ).fetchall()
        invites_view = [
            GroupInviteView(
                invite_id=ir["id"],
                max_participants=int(ir["max_participants"]),
                revoked=bool(ir["revoked"]),
                expires_at=float(ir["expires_at"]),
                created_at=float(ir["created_at"]),
            )
            for ir in inv_rows
        ]

    act_rows = conn.execute(
        "SELECT id, event_type, summary, created_at FROM group_activity WHERE group_id=? ORDER BY id DESC LIMIT 20",
        (group_id,),
    ).fetchall()
    activity_view = [
        GroupActivityView(
            id=int(ar["id"]),
            event_type=ar["event_type"],
            summary=ar["summary"],
            created_at=float(ar["created_at"]),
        )
        for ar in act_rows
    ]

    rest_id = grp["restaurant_id"]
    rest_name = restaurants[rest_id]["name"] if rest_id and rest_id in restaurants else None

    return GroupOrderView(
        group_id=grp["id"],
        name=grp["name"],
        owner_uid=int(grp["owner_uid"]),
        viewer_uid=int(viewer_uid),
        is_owner=is_owner,
        restaurant_id=rest_id,
        restaurant_name=rest_name,
        city=grp["city"],
        group_budget=int(grp["group_budget"]),
        remaining_budget=max(0, int(grp["group_budget"]) - total),
        status=status,
        cart_version=int(grp["cart_version"]),
        total=total,
        eta_minutes=max_eta,
        order_id=grp["order_id"],
        delivery_address=(owner_profile.address or owner_profile.city) if is_owner else None,
        created_at=float(grp["created_at"]),
        expires_at=float(grp["expires_at"]),
        members=members_view,
        items=items_view,
        invitations=invites_view,
        activity=activity_view,
    )


def create_group_order(owner_uid: int, req: GroupCreateRequest) -> dict[str, Any]:
    now = time.time()
    group_id = f"grp_{secrets.token_urlsafe(10)}"
    expires_at = now + (req.ttl_minutes * 60)

    if req.restaurant_id:
        if req.restaurant_id not in restaurants:
            raise CommerceError("RESTAURANT_NOT_FOUND", f"Unknown restaurant '{req.restaurant_id}'", status_code=404)
        if not restaurants[req.restaurant_id]["is_open"]:
            raise CommerceError("RESTAURANT_CLOSED", "Selected restaurant is currently closed", status_code=400)

    with db_manager.transaction() as conn:
        u_row = conn.execute("SELECT email, profile FROM users WHERE id=?", (owner_uid,)).fetchone()
        if not u_row:
            raise CommerceError("UNAUTHORIZED", "Unknown user", status_code=401)
        prof = Profile.model_validate_json(u_row["profile"])
        if req.restaurant_id and restaurants[req.restaurant_id]["city"].casefold() != prof.city.casefold():
            raise CommerceError("CITY_MISMATCH", "Restaurant is not in your city", status_code=400)

        conn.execute(
            """
            INSERT INTO group_orders(
                id, name, owner_uid, restaurant_id, city, group_budget,
                status, cart_version, created_at, expires_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                group_id,
                req.name.strip(),
                owner_uid,
                req.restaurant_id,
                prof.city,
                req.group_budget,
                "OPEN",
                1,
                now,
                expires_at,
                now,
            ),
        )
        conn.execute(
            "INSERT INTO group_members(group_id, uid, role, display_name, joined_at) VALUES(?,?,?,?,?)",
            (group_id, owner_uid, "owner", _member_label(owner_uid, u_row["email"]), now),
        )
        raw_token = secrets.token_urlsafe(24)
        inv_id = f"inv_{secrets.token_urlsafe(8)}"
        conn.execute(
            """
            INSERT INTO group_invitations(id, group_id, token_hash, created_by, max_participants, revoked, expires_at, created_at)
            VALUES(?,?,?,?,?,0,?,?)
            """,
            (inv_id, group_id, digest(raw_token), owner_uid, req.max_participants, expires_at, now),
        )
        _log_activity(conn, group_id, owner_uid, "group_created", f"Created group order '{req.name.strip()}'")
        view = _build_group_view(conn, group_id, owner_uid)

    return {
        "group": view.model_dump(),
        "invite_id": inv_id,
        "invite_token": raw_token,
        "invite_url": f"/?join_group={raw_token}",
    }


def list_user_groups(user_id: int) -> list[GroupOrderView]:
    with db_manager.transaction() as conn:
        rows = conn.execute(
            """
            SELECT g.id FROM group_orders g
            JOIN group_members gm ON gm.group_id = g.id
            WHERE gm.uid=?
            ORDER BY g.updated_at DESC
            """,
            (user_id,),
        ).fetchall()
        return [_build_group_view(conn, r["id"], user_id) for r in rows]


def get_group_order(user_id: int, group_id: str) -> GroupOrderView:
    with db_manager.transaction() as conn:
        return _build_group_view(conn, group_id, user_id)


def create_group_invitation(owner_uid: int, group_id: str, req: GroupInviteCreateRequest) -> dict[str, Any]:
    now = time.time()
    raw_token = secrets.token_urlsafe(24)
    inv_id = f"inv_{secrets.token_urlsafe(8)}"
    expires_at = now + (req.ttl_minutes * 60)

    with db_manager.transaction() as conn:
        grp = _load_group_or_404(conn, group_id)
        _require_owner(grp, owner_uid)
        status = _sync_expiry(conn, grp)
        if status not in ("OPEN", "LOCKED"):
            raise CommerceError("GROUP_CLOSED", f"Cannot create invitation for {status} group", status_code=400)
        conn.execute(
            """
            INSERT INTO group_invitations(id, group_id, token_hash, created_by, max_participants, revoked, expires_at, created_at)
            VALUES(?,?,?,?,?,0,?,?)
            """,
            (inv_id, group_id, digest(raw_token), owner_uid, req.max_participants, expires_at, now),
        )
        _log_activity(conn, group_id, owner_uid, "invite_created", "Created new group invitation link")
    return {"invite_id": inv_id, "invite_token": raw_token, "invite_url": f"/?join_group={raw_token}", "expires_at": expires_at}


def revoke_group_invitation(owner_uid: int, group_id: str, invite_id: str) -> GroupOrderView:
    with db_manager.transaction() as conn:
        grp = _load_group_or_404(conn, group_id)
        _require_owner(grp, owner_uid)
        cur = conn.execute(
            "UPDATE group_invitations SET revoked=1 WHERE id=? AND group_id=?", (invite_id, group_id)
        )
        if cur.rowcount == 0:
            raise CommerceError("INVITE_NOT_FOUND", "Invitation not found", status_code=404)
        _log_activity(conn, group_id, owner_uid, "invite_revoked", "Revoked group invitation")
        view = _build_group_view(conn, group_id, owner_uid)
    _publish(group_id, "invite_revoked", "Invitation revoked")
    return view


def join_group_by_token(user_id: int, raw_token: str) -> GroupOrderView:
    now = time.time()
    t_hash = digest(raw_token.strip())
    with db_manager.transaction() as conn:
        inv = conn.execute("SELECT * FROM group_invitations WHERE token_hash=?", (t_hash,)).fetchone()
        if not inv:
            raise CommerceError("INVALID_INVITE", "Invalid invitation link", status_code=404)
        if inv["revoked"]:
            raise CommerceError("INVITE_REVOKED", "This invitation has been revoked", status_code=410)
        if now > float(inv["expires_at"]):
            raise CommerceError("INVITE_EXPIRED", "This invitation has expired", status_code=410)

        group_id = inv["group_id"]
        grp = _load_group_or_404(conn, group_id)
        status = _sync_expiry(conn, grp)
        if status != "OPEN":
            raise CommerceError("GROUP_NOT_OPEN", f"Cannot join group in status '{status}'", status_code=400)

        existing = conn.execute(
            "SELECT 1 FROM group_members WHERE group_id=? AND uid=?", (group_id, user_id)
        ).fetchone()
        if existing:
            return _build_group_view(conn, group_id, user_id)

        cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM group_members WHERE group_id=?", (group_id,)
        ).fetchone()["c"]
        if int(cnt) >= int(inv["max_participants"]):
            raise CommerceError("GROUP_FULL", "This group order has reached maximum participants", status_code=400)

        u_row = conn.execute("SELECT email, profile FROM users WHERE id=?", (user_id,)).fetchone()
        if not u_row:
            raise CommerceError("UNAUTHORIZED", "Unknown user", status_code=401)
        prof = Profile.model_validate_json(u_row["profile"])
        if prof.city.casefold() != grp["city"].casefold():
            raise CommerceError(
                "CITY_MISMATCH",
                f"Group order is in {grp['city']}, but your profile city is {prof.city}",
                status_code=400,
            )

        label = _member_label(user_id, u_row["email"])
        conn.execute(
            "INSERT INTO group_members(group_id, uid, role, display_name, joined_at) VALUES(?,?,?,?,?)",
            (group_id, user_id, "member", label, now),
        )
        # Genuinely new member invalidates all active confirmations & increments cart_version
        conn.execute(
            "UPDATE group_orders SET cart_version=cart_version+1, updated_at=? WHERE id=?",
            (now, group_id),
        )
        _invalidate_group_confirmation(conn, group_id)

        # Revalidate allocations with the new member present (existing shared_with lists preserved)
        rem_members = [
            int(mr["uid"])
            for mr in conn.execute("SELECT uid FROM group_members WHERE group_id=?", (group_id,)).fetchall()
        ]
        rem_items = [
            dict(r)
            for r in conn.execute("SELECT * FROM group_cart_items WHERE group_id=?", (group_id,)).fetchall()
        ]
        owner_row = conn.execute("SELECT profile FROM users WHERE id=?", (grp["owner_uid"],)).fetchone()
        owner_prof = Profile.model_validate_json(owner_row["profile"]) if owner_row else Profile()
        _validate_group_allocations_and_safety(
            conn, rem_items, rem_members, owner_prof, int(grp["group_budget"])
        )

        _log_activity(conn, group_id, user_id, "member_joined", f"{label} joined the group")
        view = _build_group_view(conn, group_id, user_id)
    _publish(group_id, "member_joined", f"{label} joined")
    return view


_DIET_STRICTNESS = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}


def _more_restrictive_diet(d1: str | None, d2: str | None) -> str:
    a = d1 or "nonveg"
    b = d2 or "nonveg"
    return a if _DIET_STRICTNESS.get(a, 0) >= _DIET_STRICTNESS.get(b, 0) else b


def _load_effective_member_constraints(
    conn, group_id: str, member_uid: int, base_prof: Profile
) -> tuple[Profile, list[str], list[str], int | None, int | None]:
    row = conn.execute(
        "SELECT * FROM group_member_constraints WHERE group_id=? AND uid=?",
        (group_id, member_uid),
    ).fetchone()
    extra_allergens = json.loads(row["extra_allergens"] or "[]") if row else []
    extra_diet = row["extra_diet"] if row else None
    max_total_limit = int(row["max_total_limit"]) if (row and row["max_total_limit"] is not None) else None
    max_eta = int(row["max_eta"]) if (row and row["max_eta"] is not None) else None
    eff_diet = _more_restrictive_diet(base_prof.diet, extra_diet)
    merged_allergens = list(dict.fromkeys([*base_prof.allergens, *extra_allergens]))
    eff_prof = base_prof.model_copy(update={"diet": eff_diet, "allergens": merged_allergens})
    official, unknown = parse_exclusions(merged_allergens, "")
    return eff_prof, official, unknown, max_total_limit, max_eta


def set_group_member_constraints(
    user_id: int,
    group_id: str,
    allergens: list[str] | None = None,
    diets: list[str] | None = None,
    max_total: int | None = None,
    max_eta: int | None = None,
) -> list[str]:
    """Persist transient group-order constraints without modifying saved user profile; return conflicting item names."""
    now = time.time()
    conflicts: list[str] = []
    changed = False
    with db_manager.transaction() as conn:
        _require_member(conn, group_id, user_id)
        row = conn.execute(
            "SELECT * FROM group_member_constraints WHERE group_id=? AND uid=?",
            (group_id, user_id),
        ).fetchone()
        cur_allergens = json.loads(row["extra_allergens"] or "[]") if row else []
        cur_diet = row["extra_diet"] if row else None
        cur_total = int(row["max_total_limit"]) if (row and row["max_total_limit"] is not None) else None
        cur_eta = int(row["max_eta"]) if (row and row["max_eta"] is not None) else None

        new_allergens = list(dict.fromkeys([*cur_allergens, *(allergens or [])]))
        new_diet = cur_diet
        for d in diets or []:
            new_diet = _more_restrictive_diet(new_diet, d)
        new_total = min(cur_total, max_total) if (cur_total is not None and max_total is not None) else (max_total if max_total is not None else cur_total)
        new_eta = min(cur_eta, max_eta) if (cur_eta is not None and max_eta is not None) else (max_eta if max_eta is not None else cur_eta)

        changed = (
            new_allergens != cur_allergens
            or new_diet != cur_diet
            or new_total != cur_total
            or new_eta != cur_eta
        )
        if changed:
            conn.execute(
                """
                INSERT INTO group_member_constraints(group_id, uid, extra_allergens, extra_diet, max_total_limit, max_eta, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(group_id, uid) DO UPDATE SET
                    extra_allergens=excluded.extra_allergens,
                    extra_diet=excluded.extra_diet,
                    max_total_limit=excluded.max_total_limit,
                    max_eta=excluded.max_eta,
                    updated_at=excluded.updated_at
                """,
                (group_id, user_id, json.dumps(new_allergens), new_diet, new_total, new_eta, now),
            )
            conn.execute(
                """
                UPDATE group_orders
                SET confirmation_id=NULL, confirmation_stage=0, confirmation_expiry=NULL, cart_version=cart_version+1
                WHERE id=?
                """,
                (group_id,),
            )
            _log_activity(conn, group_id, user_id, "constraints_updated", "Updated safety restrictions")

        # Check existing group cart items affecting this user for conflicts
        u_row = conn.execute("SELECT profile FROM users WHERE id=?", (user_id,)).fetchone()
        base_prof = Profile.model_validate_json(u_row["profile"]) if u_row else Profile()
        eff_prof, official, unknown, _, _ = _load_effective_member_constraints(conn, group_id, user_id, base_prof)
        cart_rows = conn.execute("SELECT * FROM group_cart_items WHERE group_id=?", (group_id,)).fetchall()
        for cr in cart_rows:
            sw = json.loads(cr["shared_with"] or "[]")
            affects = int(cr["intended_uid"]) == int(user_id) or (bool(cr["is_shared"]) and int(user_id) in sw)
            if affects:
                d_obj = catalog.get(cr["dish_id"])
                if d_obj and not is_dish_safe(d_obj, eff_prof, official, unknown, budget_limit=None):
                    conflicts.append(d_obj.name)
    if changed:
        _publish(group_id, "constraints_updated", "Safety restrictions updated")
    return conflicts


def _validate_group_allocations_and_safety(
    conn,
    item_rows: list[dict[str, Any]],
    member_uids: list[int],
    owner_profile: Profile,
    group_budget: int,
) -> None:
    """Validate total group budget, all member diet/allergen rules, and cumulative individual budgets."""
    total, subtotals, computed, max_cart_eta = allocate_group_costs(item_rows, member_uids, owner_profile)
    if total > group_budget:
        raise CommerceError(
            "GROUP_BUDGET_EXCEEDED",
            f"Group total ₹{total} exceeds group budget ₹{group_budget}",
            status_code=400,
        )

    group_id = item_rows[0].get("group_id") if item_rows else None
    profiles: dict[int, Profile] = {}
    eff_cache: dict[int, tuple[Profile, list[str], list[str], int | None, int | None]] = {}
    for m_uid in member_uids:
        u_row = conn.execute("SELECT profile FROM users WHERE id=?", (m_uid,)).fetchone()
        if not u_row:
            raise CommerceError("MEMBER_NOT_FOUND", f"Member #{m_uid} not found", status_code=404)
        prof = Profile.model_validate_json(u_row["profile"])
        profiles[m_uid] = prof
        if group_id:
            eff_cache[m_uid] = _load_effective_member_constraints(conn, group_id, m_uid, prof)
        else:
            official, unknown = parse_exclusions(prof.allergens, "")
            eff_cache[m_uid] = (prof, official, unknown, None, None)

    for ci in computed:
        dish = ci["dish"]
        targets = ci["shared_with"] if (ci["is_shared"] and ci["shared_with"]) else [ci["intended_uid"]]
        for m_uid in targets:
            eff_prof, official, unknown, _, max_eta = eff_cache[m_uid]
            if not is_dish_safe(dish, eff_prof, official, unknown, budget_limit=None):
                raise CommerceError(
                    "DIET_OR_ALLERGEN_VIOLATION",
                    f"Dish '{dish.name}' violates dietary or allergen restrictions for member #{m_uid}",
                    status_code=400,
                )
            if max_eta is not None and with_eta(dish, owner_profile).eta > max_eta:
                raise CommerceError(
                    "ETA_EXCEEDED",
                    f"Dish '{dish.name}' exceeds the requested delivery ETA limit of {max_eta} minutes",
                    status_code=400,
                )

    for m_uid, m_sub in subtotals.items():
        prof = profiles.get(m_uid)
        if prof and m_sub > prof.budget:
            raise CommerceError(
                "INDIVIDUAL_BUDGET_EXCEEDED",
                f"Allocated subtotal ₹{m_sub} exceeds member #{m_uid}'s individual budget of ₹{prof.budget}",
                status_code=400,
            )
        _, _, _, max_total_limit, _ = eff_cache[m_uid]
        if max_total_limit is not None and total > max_total_limit:
            raise CommerceError(
                "BUDGET_EXCEEDED",
                f"Group total ₹{total} exceeds the requested order limit of ₹{max_total_limit}",
                status_code=400,
            )


def mutate_group_cart(actor_uid: int, group_id: str, req: GroupCartItemRequest) -> GroupOrderView:
    now = time.time()
    if req.dish_id not in catalog:
        raise CommerceError("DISH_NOT_FOUND", f"Unknown dish '{req.dish_id}'", status_code=404)
    dish = catalog[req.dish_id]

    with db_manager.transaction() as conn:
        grp = _load_group_or_404(conn, group_id)
        _require_member(conn, group_id, actor_uid)
        status = _sync_expiry(conn, grp)
        if status == "LOCKED":
            raise CommerceError("GROUP_LOCKED", "Group cart is locked by the owner", status_code=400)
        if status != "OPEN":
            raise CommerceError("GROUP_NOT_OPEN", f"Cannot modify cart when group is {status}", status_code=400)

        if req.expected_version is not None and int(req.expected_version) != int(grp["cart_version"]):
            raise CommerceError(
                "CART_VERSION_CONFLICT",
                "Group cart was updated by another participant. Please refresh and retry.",
                status_code=409,
            )

        is_owner = int(grp["owner_uid"]) == int(actor_uid)
        existing = None
        if req.item_id is not None:
            existing = conn.execute(
                "SELECT * FROM group_cart_items WHERE id=? AND group_id=?",
                (req.item_id, group_id),
            ).fetchone()
            if not existing:
                raise CommerceError("ITEM_NOT_FOUND", "Group cart item not found", status_code=404)
            intended_uid = int(existing["intended_uid"])
            is_shared_bool = bool(existing["is_shared"])
            is_shared_int = int(existing["is_shared"])
            existing_shared_with = json.loads(existing["shared_with"] or "[]")
            if existing["dish_id"] != req.dish_id:
                raise CommerceError("INVALID_ITEM", "Dish ID does not match cart item row", status_code=400)
        else:
            intended_uid = req.intended_uid if req.intended_uid is not None else actor_uid
            is_shared_bool = req.is_shared
            is_shared_int = 1 if req.is_shared else 0
            existing_shared_with = req.shared_with
            existing = conn.execute(
                "SELECT * FROM group_cart_items WHERE group_id=? AND dish_id=? AND intended_uid=? AND is_shared=?",
                (group_id, req.dish_id, intended_uid, is_shared_int),
            ).fetchone()
            if existing and not existing_shared_with:
                existing_shared_with = json.loads(existing["shared_with"] or "[]")

        if intended_uid != actor_uid and not is_owner:
            raise CommerceError("FORBIDDEN", "Members can only modify their own items", status_code=403)
        _require_member(conn, group_id, intended_uid)

        if not dish.opened:
            raise CommerceError("RESTAURANT_CLOSED", f"Restaurant '{dish.restaurant}' is closed", status_code=400)
        if dish.city.casefold() != grp["city"].casefold():
            raise CommerceError("CITY_MISMATCH", f"Dish is in {dish.city}, group is in {grp['city']}", status_code=400)
        if grp["restaurant_id"] and grp["restaurant_id"] != dish.restaurant_id:
            rest_name = restaurants.get(grp["restaurant_id"], {}).get("name", grp["restaurant_id"])
            raise CommerceError(
                "SINGLE_RESTAURANT_ONLY",
                f"Group cart is locked to {rest_name}. All items must be from the same restaurant.",
                status_code=400,
            )

        cur_qty = int(existing["quantity"]) if existing else 0
        new_qty = (cur_qty + req.quantity) if req.mode == "add" else req.quantity
        if req.mode == "add" and req.quantity <= 0:
            raise CommerceError("INVALID_QUANTITY", "Quantity to add must be positive", status_code=400)
        if new_qty < 0 or new_qty > 20:
            raise CommerceError("INVALID_QUANTITY", "Quantity must be between 0 and 20", status_code=400)

        member_rows = conn.execute(
            "SELECT uid FROM group_members WHERE group_id=?", (group_id,)
        ).fetchall()
        member_uids = [int(mr["uid"]) for mr in member_rows]
        all_uids_set = set(member_uids)
        owner_row = conn.execute("SELECT profile FROM users WHERE id=?", (grp["owner_uid"],)).fetchone()
        owner_prof = Profile.model_validate_json(owner_row["profile"]) if owner_row else Profile()

        if new_qty == 0:
            if not existing:
                raise CommerceError("ITEM_NOT_FOUND", "Item not in group cart", status_code=404)
            conn.execute("DELETE FROM group_cart_items WHERE id=?", (existing["id"],))
            ev_type = "item_removed"
            ev_summary = f"Removed {dish.name}"
        else:
            if is_shared_bool:
                target_uids = sorted({int(x) for x in (existing_shared_with or member_uids)})
                if not target_uids or any(x not in all_uids_set for x in target_uids):
                    raise CommerceError("INVALID_SHARED_MEMBERS", "Invalid shared_with member list", status_code=400)
                shared_json = json.dumps(target_uids)
            else:
                shared_json = "[]"

            all_items = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM group_cart_items WHERE group_id=?", (group_id,)
                ).fetchall()
            ]
            simulated: list[dict[str, Any]] = []
            replaced = False
            for r in all_items:
                if existing and r["id"] == existing["id"]:
                    simulated.append({**r, "quantity": new_qty, "shared_with": shared_json})
                    replaced = True
                else:
                    simulated.append(r)
            if not replaced:
                simulated.append(
                    {
                        "id": 0,
                        "group_id": group_id,
                        "dish_id": req.dish_id,
                        "intended_uid": intended_uid,
                        "quantity": new_qty,
                        "is_shared": is_shared_int,
                        "shared_with": shared_json,
                    }
                )
            _validate_group_allocations_and_safety(
                conn, simulated, member_uids, owner_prof, int(grp["group_budget"])
            )

            if existing:
                conn.execute(
                    "UPDATE group_cart_items SET quantity=?, shared_with=?, updated_at=? WHERE id=?",
                    (new_qty, shared_json, now, existing["id"]),
                )
                ev_type = "quantity_updated"
                ev_summary = f"Updated {dish.name} to {new_qty}"
            else:
                conn.execute(
                    """
                    INSERT INTO group_cart_items(group_id, dish_id, intended_uid, added_by_uid, quantity, is_shared, shared_with, updated_at)
                    VALUES(?,?,?,?,?,?,?,?)
                    """,
                    (group_id, req.dish_id, intended_uid, actor_uid, new_qty, is_shared_int, shared_json, now),
                )
                ev_type = "item_added"
                ev_summary = f"Added {new_qty} × {dish.name}"

        # Clear restaurant_id if cart is now empty
        rem_cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM group_cart_items WHERE group_id=?", (group_id,)
        ).fetchone()["c"]
        new_rest_id = grp["restaurant_id"] or dish.restaurant_id
        if int(rem_cnt) == 0:
            new_rest_id = None

        conn.execute(
            "UPDATE group_orders SET restaurant_id=?, cart_version=cart_version+1, updated_at=? WHERE id=?",
            (new_rest_id, now, group_id),
        )
        _invalidate_group_confirmation(conn, group_id)
        _log_activity(conn, group_id, actor_uid, ev_type, ev_summary)
        view = _build_group_view(conn, group_id, actor_uid)

    _publish(group_id, ev_type, ev_summary)
    return view


def lock_group_cart(owner_uid: int, group_id: str, locked: bool) -> GroupOrderView:
    with db_manager.transaction() as conn:
        grp = _load_group_or_404(conn, group_id)
        _require_owner(grp, owner_uid)
        status = _sync_expiry(conn, grp)
        if status not in ("OPEN", "LOCKED"):
            raise CommerceError("GROUP_CLOSED", f"Cannot lock/unlock group in status {status}", status_code=400)
        new_status = "LOCKED" if locked else "OPEN"
        conn.execute(
            "UPDATE group_orders SET status=?, updated_at=? WHERE id=?",
            (new_status, time.time(), group_id),
        )
        ev_type = "cart_locked" if locked else "cart_unlocked"
        _log_activity(conn, group_id, owner_uid, ev_type, f"Group cart {new_status.lower()}")
        view = _build_group_view(conn, group_id, owner_uid)
    _publish(group_id, ev_type, f"Cart {new_status.lower()}")
    return view


def update_group_budget(owner_uid: int, group_id: str, group_budget: int) -> GroupOrderView:
    with db_manager.transaction() as conn:
        grp = _load_group_or_404(conn, group_id)
        _require_owner(grp, owner_uid)
        status = _sync_expiry(conn, grp)
        if status not in ("OPEN", "LOCKED"):
            raise CommerceError("GROUP_CLOSED", f"Cannot update budget in status {status}", status_code=400)
        conn.execute(
            "UPDATE group_orders SET group_budget=?, updated_at=? WHERE id=?",
            (group_budget, time.time(), group_id),
        )
        _invalidate_group_confirmation(conn, group_id)
        _log_activity(conn, group_id, owner_uid, "budget_updated", f"Updated group budget to ₹{group_budget}")
        view = _build_group_view(conn, group_id, owner_uid)
    _publish(group_id, "budget_updated", f"Budget updated to ₹{group_budget}")
    return view


def _apply_member_departure(conn, grp, departing_uid: int) -> None:
    """Remove departing member's personal items, update shared_with, and revalidate remaining allocations."""
    group_id = grp["id"]
    status = _sync_expiry(conn, grp)
    if status in ("ORDERED", "CANCELLED", "EXPIRED"):
        raise CommerceError(
            "GROUP_TERMINAL",
            f"Cannot modify membership of a {status} group order",
            status_code=400,
        )
    if status == "LOCKED":
        raise CommerceError(
            "GROUP_LOCKED",
            "Unlock the group cart before changing membership",
            status_code=400,
        )

    conn.execute(
        "DELETE FROM group_cart_items WHERE group_id=? AND intended_uid=? AND is_shared=0",
        (group_id, departing_uid),
    )
    shared_rows = conn.execute(
        "SELECT * FROM group_cart_items WHERE group_id=? AND is_shared=1", (group_id,)
    ).fetchall()
    for sr in shared_rows:
        sw = [int(x) for x in json.loads(sr["shared_with"] or "[]") if int(x) != int(departing_uid)]
        if not sw:
            conn.execute("DELETE FROM group_cart_items WHERE id=?", (sr["id"],))
        else:
            new_intended = sw[0] if int(sr["intended_uid"]) == int(departing_uid) else int(sr["intended_uid"])
            conn.execute(
                "UPDATE group_cart_items SET intended_uid=?, shared_with=?, updated_at=? WHERE id=?",
                (new_intended, json.dumps(sw), time.time(), sr["id"]),
            )

    conn.execute("DELETE FROM group_members WHERE group_id=? AND uid=?", (group_id, departing_uid))

    rem_members = [
        int(mr["uid"])
        for mr in conn.execute("SELECT uid FROM group_members WHERE group_id=?", (group_id,)).fetchall()
    ]
    rem_items = [
        dict(r)
        for r in conn.execute("SELECT * FROM group_cart_items WHERE group_id=?", (group_id,)).fetchall()
    ]
    owner_row = conn.execute("SELECT profile FROM users WHERE id=?", (grp["owner_uid"],)).fetchone()
    owner_prof = Profile.model_validate_json(owner_row["profile"]) if owner_row else Profile()
    _validate_group_allocations_and_safety(
        conn, rem_items, rem_members, owner_prof, int(grp["group_budget"])
    )

    new_rest = grp["restaurant_id"] if rem_items else None
    conn.execute(
        "UPDATE group_orders SET restaurant_id=?, cart_version=cart_version+1, updated_at=? WHERE id=?",
        (new_rest, time.time(), group_id),
    )
    _invalidate_group_confirmation(conn, group_id)


def remove_group_member(owner_uid: int, group_id: str, target_uid: int) -> GroupOrderView:
    if int(owner_uid) == int(target_uid):
        raise CommerceError("INVALID_ACTION", "Owner cannot remove themselves; cancel the group instead", status_code=400)
    with db_manager.transaction() as conn:
        grp = _load_group_or_404(conn, group_id)
        _require_owner(grp, owner_uid)
        _require_member(conn, group_id, target_uid)
        _apply_member_departure(conn, grp, target_uid)
        _log_activity(conn, group_id, owner_uid, "member_removed", f"Removed member #{target_uid}")
        view = _build_group_view(conn, group_id, owner_uid)
    _publish(group_id, "member_left", f"Member #{target_uid} removed")
    return view


def leave_group(user_id: int, group_id: str) -> dict[str, Any]:
    with db_manager.transaction() as conn:
        grp = _load_group_or_404(conn, group_id)
        _require_member(conn, group_id, user_id)
        if int(grp["owner_uid"]) == int(user_id):
            raise CommerceError("OWNER_CANNOT_LEAVE", "Group owner cannot leave; cancel the group instead", status_code=400)
        _apply_member_departure(conn, grp, user_id)
        _log_activity(conn, group_id, user_id, "member_left", f"Member #{user_id} left the group")
    _publish(group_id, "member_left", f"Member #{user_id} left")
    return {"left": True, "group_id": group_id}


def cancel_group(owner_uid: int, group_id: str) -> GroupOrderView:
    with db_manager.transaction() as conn:
        grp = _load_group_or_404(conn, group_id)
        _require_owner(grp, owner_uid)
        if grp["status"] == "ORDERED":
            raise CommerceError("ALREADY_ORDERED", "Cannot cancel an already placed group order", status_code=400)
        conn.execute(
            "UPDATE group_orders SET status='CANCELLED', updated_at=? WHERE id=?",
            (time.time(), group_id),
        )
        _invalidate_group_confirmation(conn, group_id)
        _log_activity(conn, group_id, owner_uid, "group_cancelled", "Group order cancelled by owner")
        view = _build_group_view(conn, group_id, owner_uid)
    _publish(group_id, "group_cancelled", "Group order cancelled")
    return view


def _revalidate_group_for_checkout(conn, grp, view: GroupOrderView) -> None:
    if not view.items:
        raise CommerceError("EMPTY_CART", "Group cart is empty", status_code=400)
    if not view.restaurant_id or view.restaurant_id not in restaurants:
        raise CommerceError("RESTAURANT_NOT_FOUND", "Group restaurant not found", status_code=404)
    if not restaurants[view.restaurant_id]["is_open"]:
        raise CommerceError("RESTAURANT_CLOSED", f"{view.restaurant_name} is currently closed", status_code=400)
    owner_row = conn.execute("SELECT profile FROM users WHERE id=?", (grp["owner_uid"],)).fetchone()
    owner_prof = Profile.model_validate_json(owner_row["profile"]) if owner_row else Profile()
    item_rows = [
        dict(r)
        for r in conn.execute("SELECT * FROM group_cart_items WHERE group_id=?", (grp["id"],)).fetchall()
    ]
    member_uids = [m.uid for m in view.members]
    _validate_group_allocations_and_safety(conn, item_rows, member_uids, owner_prof, int(grp["group_budget"]))


def preview_group_order(owner_uid: int, group_id: str) -> GroupCheckoutPreview:
    now = time.time()
    with db_manager.transaction() as conn:
        grp = _load_group_or_404(conn, group_id)
        _require_owner(grp, owner_uid)
        status = _sync_expiry(conn, grp)
        if status not in ("OPEN", "LOCKED"):
            raise CommerceError("GROUP_CLOSED", f"Cannot preview group in status {status}", status_code=400)
        view = _build_group_view(conn, group_id, owner_uid)
        _revalidate_group_for_checkout(conn, grp, view)

        item_rows = conn.execute(
            "SELECT * FROM group_cart_items WHERE group_id=? ORDER BY id ASC", (group_id,)
        ).fetchall()
        c_hash = _cart_hash(group_id, view.cart_version, item_rows, view.total)
        conf_id = f"gconf_{secrets.token_urlsafe(18)}"
        exp = now + settings.confirmation_ttl_seconds
        conn.execute(
            """
            UPDATE group_orders
            SET confirmation_id=?, confirmation_stage=1, confirmation_expiry=?, confirmation_cart_hash=?
            WHERE id=?
            """,
            (conf_id, exp, c_hash, group_id),
        )

    return GroupCheckoutPreview(
        group_id=group_id,
        confirmation_id=conf_id,
        requires_second_confirmation=view.total > 2000,
        restaurant_id=view.restaurant_id or "",
        restaurant_name=view.restaurant_name or "",
        participants=view.members,
        items=view.items,
        total=view.total,
        eta_minutes=view.eta_minutes,
        delivery_address=view.delivery_address,
        cart_version=view.cart_version,
        expires_at=exp,
    )


def place_group_order(owner_uid: int, group_id: str, confirmation_id: str) -> GroupPlaceOrderResponse:
    now = time.time()
    with db_manager.transaction() as conn:
        grp = _load_group_or_404(conn, group_id)
        _require_owner(grp, owner_uid)
        status = _sync_expiry(conn, grp)
        if status == "ORDERED" or grp["order_id"]:
            raise CommerceError("DUPLICATE_ORDER", "Group order has already been placed", status_code=409)
        if status not in ("OPEN", "LOCKED"):
            raise CommerceError("GROUP_CLOSED", f"Cannot place order in status {status}", status_code=400)

        stored_cid = grp["confirmation_id"]
        if not stored_cid or stored_cid != confirmation_id:
            raise CommerceError("INVALID_CONFIRMATION", "Invalid or stale group confirmation ID", status_code=400)
        if not grp["confirmation_expiry"] or now > float(grp["confirmation_expiry"]):
            _invalidate_group_confirmation(conn, group_id)
            raise CommerceError("CONFIRMATION_EXPIRED", "Group confirmation expired. Please request a new preview.", status_code=400)

        view = _build_group_view(conn, group_id, owner_uid)
        _revalidate_group_for_checkout(conn, grp, view)
        item_rows = conn.execute(
            "SELECT * FROM group_cart_items WHERE group_id=? ORDER BY id ASC", (group_id,)
        ).fetchall()
        c_hash = _cart_hash(group_id, view.cart_version, item_rows, view.total)
        if grp["confirmation_cart_hash"] != c_hash:
            _invalidate_group_confirmation(conn, group_id)
            raise CommerceError("CART_CHANGED", "Group cart changed since preview. Please request a new preview.", status_code=409)

        stage = int(grp["confirmation_stage"] or 1)
        if view.total > 2000 and stage == 1:
            stage2_cid = f"gconf_{secrets.token_urlsafe(18)}"
            exp = now + settings.confirmation_ttl_seconds
            conn.execute(
                """
                UPDATE group_orders
                SET confirmation_id=?, confirmation_stage=2, confirmation_expiry=?
                WHERE id=?
                """,
                (stage2_cid, exp, group_id),
            )
            return GroupPlaceOrderResponse(
                group_id=group_id,
                status="AWAITING_SECOND_CONFIRMATION",
                confirmation_id=stage2_cid,
                requires_second_confirmation=True,
                total=view.total,
                message=f"High-value group order (₹{view.total} > ₹2,000). Second confirmation required.",
            )

        # Build Cart snapshot for orders table without touching personal cart
        merged_dishes = {}
        merged_qtys: dict[str, int] = {}
        merged_lines: dict[str, int] = {}
        owner_row = conn.execute("SELECT profile FROM users WHERE id=?", (owner_uid,)).fetchone()
        owner_prof = Profile.model_validate_json(owner_row["profile"])
        for it in view.items:
            d = with_eta(catalog[it.dish_id], owner_prof)
            merged_dishes[d.dish_id] = d
            merged_qtys[d.dish_id] = merged_qtys.get(d.dish_id, 0) + it.quantity
            merged_lines[d.dish_id] = merged_lines.get(d.dish_id, 0) + it.line_total

        cart_snapshot = Cart(
            items=list(merged_dishes.values()),
            quantities=merged_qtys,
            total=view.total,
            restaurant_id=view.restaurant_id,
            restaurant_name=view.restaurant_name,
            line_totals=merged_lines,
            subtotal=view.total,
            remaining_budget=max(0, int(grp["group_budget"]) - view.total),
            estimated_delivery_time=view.eta_minutes,
        )
        oid = f"GRP{secrets.token_hex(3).upper()}"
        conn.execute(
            "INSERT INTO orders(id, uid, cart, created, address, eta) VALUES(?,?,?,?,?,?)",
            (
                oid,
                owner_uid,
                cart_snapshot.model_dump_json(),
                now,
                view.delivery_address or owner_prof.city,
                view.eta_minutes,
            ),
        )
        conn.execute(
            "UPDATE group_orders SET status='ORDERED', order_id=?, updated_at=? WHERE id=?",
            (oid, now, group_id),
        )
        _invalidate_group_confirmation(conn, group_id)
        _log_activity(conn, group_id, owner_uid, "order_placed", f"Placed group order {oid} (₹{view.total})")

    _publish(group_id, "order_placed", f"Order {oid} placed!")
    return GroupPlaceOrderResponse(
        group_id=group_id,
        status="ORDERED",
        order_id=oid,
        requires_second_confirmation=False,
        total=view.total,
        message=f"Group order {oid} placed successfully!",
    )


def _parse_group_chat_intent(text: str) -> dict[str, Any]:
    """Structured intent parser for group chat (handles negation, questions, price vs qty, ambiguity)."""
    from app.ai.intent import extract_intent, normalize_text

    norm = normalize_text(text)
    low = norm.lower()
    ext = extract_intent(norm)

    if ext.negated:
        if "lock" in low:
            return {"action": "negated", "message": "Okay, your group cart remains open."}
        return {"action": "negated", "message": "Okay, I will not modify your group order."}

    if ext.action == "group_create":
        name = (
            "Lunch Group Order"
            if "lunch" in low
            else ("Dinner Group Order" if "dinner" in low else "Group Order")
        )
        return {"action": "create", "name": name, "budget": ext.max_total_budget or 1500}

    if ext.action == "group_view":
        return {"action": "view"}
    if ext.action == "group_unlock":
        return {"action": "unlock"}
    if ext.action == "group_lock":
        return {"action": "lock"}
    if ext.action == "group_preview":
        return {"action": "preview"}
    if ext.action == "clarify":
        return {
            "action": "clarify",
            "message": ext.clarification_reason or "Which dish would you like to add to your group order?",
        }
    if ext.action == "group_add":
        return {
            "action": "add",
            "dish_query": ext.dish_name or (ext.cuisine or ""),
            "quantity": ext.quantity,
            "max_price": ext.max_item_price,
            "max_total": ext.max_total_budget,
            "allergens": ext.allergen_exclusions,
            "diets": ext.dietary_restrictions,
            "max_eta": ext.max_eta,
        }
    return {"action": "view"}


def _select_target_group(groups: list[GroupOrderView], text: str, state: dict) -> tuple[GroupOrderView | None, str | None]:
    active = [g for g in groups if g.status in ("OPEN", "LOCKED")]
    if not active:
        return None, "You do not have an active group order yet. Say 'Create a group order' or use the Group Order button."
    low = text.lower()
    for g in active:
        if g.group_id.lower() in low or g.name.lower() in low:
            return g, None
    aid = state.get("active_group_id")
    if aid:
        matched = next((g for g in active if g.group_id == aid), None)
        if matched:
            return matched, None
    if len(active) > 1:
        names = ", ".join(f"'{g.name}' ({g.group_id})" for g in active[:4])
        return None, f"You have multiple active group orders ({names}). Which group order would you like to use?"
    return active[0], None


def _find_eligible_group_dish(
    user_id: int,
    city: str,
    restaurant_id: str | None,
    dish_query: str,
    max_price: int | None,
    quantity: int = 1,
    max_total: int | None = None,
    group_id: str | None = None,
    existing_total: int = 0,
    extra_allergens: list[str] | None = None,
    extra_diets: list[str] | None = None,
    max_eta: int | None = None,
):
    from app.ai.intent import dish_matches_request

    row = db_manager.fetchone("SELECT profile FROM users WHERE id=?", user_id)
    prof = Profile.model_validate_json(row["profile"]) if row else Profile()
    persisted_total = None
    persisted_eta = None
    if group_id:
        with db_manager.transaction() as conn:
            eff_prof, official, unknown, persisted_total, persisted_eta = _load_effective_member_constraints(
                conn, group_id, user_id, prof
            )
            grp_row = conn.execute("SELECT owner_uid FROM group_orders WHERE id=?", (group_id,)).fetchone()
            owner_row = conn.execute("SELECT profile FROM users WHERE id=?", (grp_row["owner_uid"],)).fetchone() if grp_row else None
            owner_prof = Profile.model_validate_json(owner_row["profile"]) if owner_row else eff_prof
    else:
        eff_prof = prof
        owner_prof = prof
        official, unknown = parse_exclusions(prof.allergens, "")

    # Merge transient constraints from current turn
    if extra_allergens:
        merged = list(dict.fromkeys([*eff_prof.allergens, *extra_allergens]))
        eff_prof = eff_prof.model_copy(update={"allergens": merged})
        official, unknown = parse_exclusions(merged, "")
    for dt in extra_diets or []:
        eff_prof = eff_prof.model_copy(update={"diet": _more_restrictive_diet(eff_prof.diet, dt)})

    eff_max_total = min(persisted_total, max_total) if (persisted_total is not None and max_total is not None) else (max_total if max_total is not None else persisted_total)
    eff_max_eta = min(persisted_eta, max_eta) if (persisted_eta is not None and max_eta is not None) else (max_eta if max_eta is not None else persisted_eta)

    matches = []
    for d in catalog.values():
        if d.city.casefold() != city.casefold() or not d.opened:
            continue
        if restaurant_id and d.restaurant_id != restaurant_id:
            continue
        if max_price is not None and d.price > max_price:
            continue
        if eff_max_total is not None and (existing_total + d.price * max(1, quantity)) > eff_max_total:
            continue
        if eff_max_eta is not None and with_eta(d, owner_prof).eta > eff_max_eta:
            continue
        if not is_dish_safe(d, eff_prof, official, unknown, budget_limit=None):
            continue
        if dish_query and not dish_matches_request(d.name, d.cuisine, dish_query):
            continue
        matches.append(d)
    matches.sort(key=lambda x: (-x.rating, x.price, x.dish_id))
    return matches[0] if matches else None


def is_group_chat_intent(text: str) -> bool:
    import re as _re
    from app.ai.intent import normalize_text

    low = normalize_text(text).lower()
    if not any(
        kw in low
        for kw in ("group order", "group cart", "everyone spending", "group budget", "group")
    ):
        return False
    return bool(
        _re.search(
            r"\b(create|start|show|view|lock|unlock|preview|spending|add|how much|is|are|don'?t|do not|never|mat|nahi)\b",
            low,
        )
    )


async def handle_group_chat_via_mcp(user_id: int, text: str, state: dict, group_mcp) -> str | None:
    """Route natural-language group ordering requests through the authenticated /mcp-group session."""
    if not is_group_chat_intent(text):
        return None
    intent = _parse_group_chat_intent(text)
    if intent["action"] in ("negated", "clarify"):
        return intent["message"]

    def _unwrap(res) -> dict:
        if res.isError:
            raw = res.content[0].text if res.content else "Group operation failed."
            if "{" in raw:
                try:
                    obj = json.loads(raw[raw.index("{") :])
                    raise CommerceError(obj.get("code", "GROUP_ERROR"), obj.get("error", raw))
                except json.JSONDecodeError:
                    pass
            raise CommerceError("GROUP_ERROR", "Unable to complete group order request.")
        raw_sc = res.structuredContent or (json.loads(res.content[0].text) if res.content else {})
        return raw_sc.get("result", raw_sc) if isinstance(raw_sc, dict) else {}

    try:
        if intent["action"] == "create":
            res = _unwrap(
                await group_mcp.call_tool(
                    "create_group_order",
                    {"name": intent["name"], "group_budget": intent["budget"]},
                )
            )
            grp = res["group"]
            state["active_group_id"] = grp["group_id"]
            return (
                f"Created group order **{grp['name']}** (`{grp['group_id']}`) with budget ₹{grp['group_budget']}.\n"
                f"Shareable invite link: `{res['invite_url']}`"
            )

        groups = list_user_groups(user_id)
        target, err_msg = _select_target_group(groups, text, state)
        if err_msg or not target:
            return err_msg
        gid = target.group_id
        state["active_group_id"] = gid

        if intent["action"] == "lock":
            upd = _unwrap(await group_mcp.call_tool("lock_group_order", {"group_id": gid, "locked": True}))
            return f"Group cart **{upd['name']}** is now **LOCKED**."
        if intent["action"] == "unlock":
            upd = _unwrap(await group_mcp.call_tool("lock_group_order", {"group_id": gid, "locked": False}))
            return f"Group cart **{upd['name']}** is now **OPEN**."
        if intent["action"] == "preview":
            prev = _unwrap(await group_mcp.call_tool("preview_group_order", {"group_id": gid}))
            return (
                f"Group order preview for **{prev['restaurant_name']}**: ₹{prev['total']} "
                f"across {len(prev['participants'])} participant(s), ETA {prev['eta_minutes']} min. "
                f"Use the Group Order panel to confirm placement."
            )
        if intent["action"] == "view":
            view_res = _unwrap(await group_mcp.call_tool("view_group_order", {"group_id": gid}))
            lines = [f"- {m['display_name']}: ₹{m['subtotal']}" for m in view_res.get("members", [])]
            return (
                f"**{view_res['name']}** ({view_res['status']}) — Total: ₹{view_res['total']} / ₹{view_res['group_budget']}\n"
                + "\n".join(lines)
            )
        if intent["action"] == "add":
            conflicts: list[str] = []
            if intent.get("allergens") or intent.get("diets") or intent.get("max_eta"):
                conflicts = set_group_member_constraints(
                    user_id,
                    gid,
                    allergens=intent.get("allergens"),
                    diets=intent.get("diets"),
                    max_eta=intent.get("max_eta"),
                )
            dish = _find_eligible_group_dish(
                user_id,
                target.city,
                target.restaurant_id,
                intent["dish_query"],
                intent["max_price"],
                quantity=intent["quantity"],
                max_total=intent.get("max_total"),
                group_id=gid,
                existing_total=target.total,
                extra_allergens=intent.get("allergens"),
                extra_diets=intent.get("diets"),
                max_eta=intent.get("max_eta"),
            )
            if not dish:
                price_note = f" within ₹{intent['max_total']} total" if intent.get("max_total") else (f" under ₹{intent['max_price']}" if intent["max_price"] else "")
                eta_note = f" within {intent['max_eta']} min" if intent.get("max_eta") else ""
                conflict_note = (
                    f" Note: existing cart item(s) {', '.join(conflicts)} conflict with your new restriction and must be removed before checkout."
                    if conflicts
                    else ""
                )
                return f"No eligible dish matching '{intent['dish_query']}'{price_note}{eta_note} found for your dietary/allergen constraints.{conflict_note} Would you like to see available alternatives?"
            if intent.get("max_total"):
                set_group_member_constraints(user_id, gid, max_total=intent.get("max_total"))
            latest_ver = get_group_order(user_id, gid).cart_version
            upd = _unwrap(
                await group_mcp.call_tool(
                    "add_to_group_cart",
                    {
                        "group_id": gid,
                        "dish_id": dish.dish_id,
                        "quantity": intent["quantity"],
                        "expected_version": latest_ver,
                    },
                )
            )
            conflict_warn = (
                f" Warning: existing item(s) ({', '.join(conflicts)}) conflict with your new restriction and must be removed before checkout."
                if conflicts
                else ""
            )
            return f"Added {intent['quantity']} × {dish.name} (₹{dish.price}) to **{upd['name']}**. Group total: ₹{upd['total']}.{conflict_warn}"
    except CommerceError as exc:
        return exc.message
    return None


def handle_group_chat_command(user_id: int, text: str, state: dict) -> str | None:
    """Deterministic fallback for natural-language group ordering requests with identical safety rules."""
    if not is_group_chat_intent(text):
        return None
    intent = _parse_group_chat_intent(text)
    if intent["action"] in ("negated", "clarify"):
        return intent["message"]

    try:
        if intent["action"] == "create":
            res = create_group_order(
                user_id, GroupCreateRequest(name=intent["name"], group_budget=intent["budget"])
            )
            grp = res["group"]
            state["active_group_id"] = grp["group_id"]
            return (
                f"Created group order **{grp['name']}** (`{grp['group_id']}`) with budget ₹{grp['group_budget']}.\n"
                f"Shareable invite link: `{res['invite_url']}`"
            )

        groups = list_user_groups(user_id)
        target, err_msg = _select_target_group(groups, text, state)
        if err_msg or not target:
            return err_msg
        state["active_group_id"] = target.group_id

        if intent["action"] == "lock":
            upd = lock_group_cart(user_id, target.group_id, True)
            return f"Group cart **{upd.name}** is now **LOCKED**."
        if intent["action"] == "unlock":
            upd = lock_group_cart(user_id, target.group_id, False)
            return f"Group cart **{upd.name}** is now **OPEN**."
        if intent["action"] == "preview":
            prev = preview_group_order(user_id, target.group_id)
            return (
                f"Group order preview for **{prev.restaurant_name}**: ₹{prev.total} "
                f"across {len(prev.participants)} participant(s), ETA {prev.eta_minutes} min. "
                f"Use the Group Order panel to confirm placement."
            )
        if intent["action"] == "view":
            lines = [f"- {m.display_name}: ₹{m.subtotal}" for m in target.members]
            return (
                f"**{target.name}** ({target.status}) — Total: ₹{target.total} / ₹{target.group_budget}\n"
                + "\n".join(lines)
            )
        if intent["action"] == "add":
            conflicts: list[str] = []
            if intent.get("allergens") or intent.get("diets") or intent.get("max_eta"):
                conflicts = set_group_member_constraints(
                    user_id,
                    target.group_id,
                    allergens=intent.get("allergens"),
                    diets=intent.get("diets"),
                    max_eta=intent.get("max_eta"),
                )
            dish = _find_eligible_group_dish(
                user_id,
                target.city,
                target.restaurant_id,
                intent["dish_query"],
                intent["max_price"],
                quantity=intent["quantity"],
                max_total=intent.get("max_total"),
                group_id=target.group_id,
                existing_total=target.total,
                extra_allergens=intent.get("allergens"),
                extra_diets=intent.get("diets"),
                max_eta=intent.get("max_eta"),
            )
            if not dish:
                price_note = f" within ₹{intent['max_total']} total" if intent.get("max_total") else (f" under ₹{intent['max_price']}" if intent["max_price"] else "")
                eta_note = f" within {intent['max_eta']} min" if intent.get("max_eta") else ""
                conflict_note = (
                    f" Note: existing cart item(s) {', '.join(conflicts)} conflict with your new restriction and must be removed before checkout."
                    if conflicts
                    else ""
                )
                return f"No eligible dish matching '{intent['dish_query']}'{price_note}{eta_note} found for your dietary/allergen constraints.{conflict_note} Would you like to see available alternatives?"
            if intent.get("max_total"):
                set_group_member_constraints(user_id, target.group_id, max_total=intent.get("max_total"))
            latest_ver = get_group_order(user_id, target.group_id).cart_version
            upd = mutate_group_cart(
                user_id,
                target.group_id,
                GroupCartItemRequest(
                    dish_id=dish.dish_id,
                    quantity=intent["quantity"],
                    mode="add",
                    expected_version=latest_ver,
                ),
            )
            conflict_warn = (
                f" Warning: existing item(s) ({', '.join(conflicts)}) conflict with your new restriction and must be removed before checkout."
                if conflicts
                else ""
            )
            return f"Added {intent['quantity']} × {dish.name} (₹{dish.price}) to **{upd.name}**. Group total: ₹{upd.total}.{conflict_warn}"
    except CommerceError as exc:
        return exc.message
    return None
