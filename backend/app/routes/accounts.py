# backend/app/routes/accounts.py
from __future__ import annotations

import os
import random
import uuid
from flask import Blueprint, jsonify, request, g
from werkzeug.security import check_password_hash, generate_password_hash

from app.auth import DEFAULT_TEST_USER_ID, is_supabase_auth_configured, require_auth
from app.extensions import db
from app.models import LeagueMember, UserAccount

accounts_bp = Blueprint("accounts", __name__, url_prefix="/api/v1/account")

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_player_code() -> str:
    for _ in range(50):
        code = "P-" + "".join(random.choice(_CODE_ALPHABET) for _ in range(6))
        if not UserAccount.query.filter_by(player_id=code).first():
            return code
    return "P-" + uuid.uuid4().hex[:6].upper()


def get_or_create_account(user_id_str: str, default_username: str | None = None) -> UserAccount:
    uid = uuid.UUID(str(user_id_str))
    acct = UserAccount.query.filter_by(id=uid).first()
    if acct:
        return acct

    meta = getattr(g, "user_metadata", None) or {}
    email = getattr(g, "user_email", None) or ""
    email_prefix = email.split("@", 1)[0] if "@" in email else ""

    base_name = (
        default_username
        or meta.get("username")
        or email_prefix
        or ("epayne" if str(uid) == DEFAULT_TEST_USER_ID else f"player_{str(uid)[:6]}")
    ).strip()
    base_name = base_name[:58] or f"player_{str(uid)[:6]}"

    username = base_name
    suffix = 1
    while UserAccount.query.filter(db.func.lower(UserAccount.username) == username.lower()).first():
        suffix += 1
        username = f"{base_name}{suffix}"

    acct = UserAccount(
        id=uid,
        player_id=generate_player_code(),
        username=username,
        password_hash=None if is_supabase_auth_configured() else generate_password_hash("password"),
        settings={"notifications": True, "show_stat_hints": True},
    )
    db.session.add(acct)
    db.session.commit()

    # Bind any pending invites created using their player_id
    LeagueMember.query.filter_by(player_code=acct.player_id, user_id=None).update({"user_id": acct.id})
    db.session.commit()
    return acct


@accounts_bp.route("/auth-config", methods=["GET"])
def get_auth_config():
    """
    Public endpoint returning Supabase client URL & public anon key so the frontend
    can initialize Supabase Auth without duplicating env files.
    Never exposes SUPABASE_JWT_SECRET.
    """
    configured = is_supabase_auth_configured()
    allow_bypass = os.getenv("ALLOW_AUTH_BYPASS", "false").lower() == "true"
    return jsonify({
        "supabase_configured": configured,
        "supabase_url": os.getenv("SUPABASE_URL", "").strip() if configured else None,
        "supabase_anon_key": os.getenv("SUPABASE_ANON_KEY", "").strip() if configured else None,
        "allow_auth_bypass": allow_bypass,
    }), 200


@accounts_bp.route("/login", methods=["POST"])
def login_or_register():
    """
    Dev-mode fallback login (only enabled when ALLOW_AUTH_BYPASS=true).
    When Supabase Auth is configured and ALLOW_AUTH_BYPASS=false, clients must
    authenticate directly with Supabase Auth and send Authorization: Bearer <jwt>.
    """
    allow_bypass = os.getenv("ALLOW_AUTH_BYPASS", "false").lower() == "true"
    if not allow_bypass:
        return jsonify({
            "error": "Direct dev login is disabled. Please sign in with Supabase Auth."
        }), 403

    data = request.get_json() or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""

    if not username:
        return jsonify({"error": "Username is required"}), 400
    if len(username) < 2 or len(username) > 64:
        return jsonify({"error": "Username must be between 2 and 64 characters"}), 400

    acct = UserAccount.query.filter(db.func.lower(UserAccount.username) == username.lower()).first()

    if acct:
        if acct.password_hash and not check_password_hash(acct.password_hash, password):
            return jsonify({"error": "Incorrect password"}), 401
        LeagueMember.query.filter_by(player_code=acct.player_id, user_id=None).update({"user_id": acct.id})
        db.session.commit()
        return jsonify({"account": acct.to_dict(), "created": False}), 200

    if username.lower() == "epayne" and not UserAccount.query.filter_by(id=uuid.UUID(DEFAULT_TEST_USER_ID)).first():
        new_id = uuid.UUID(DEFAULT_TEST_USER_ID)
    else:
        new_id = uuid.uuid4()

    acct = UserAccount(
        id=new_id,
        player_id=generate_player_code(),
        username=username,
        password_hash=generate_password_hash(password or "password"),
        settings={"notifications": True, "show_stat_hints": True},
    )
    db.session.add(acct)
    db.session.commit()

    return jsonify({"account": acct.to_dict(), "created": True}), 201


@accounts_bp.route("/me", methods=["GET"])
@require_auth
def get_my_account():
    acct = get_or_create_account(g.user_id)
    payload = acct.to_dict()
    payload["email"] = getattr(g, "user_email", None)
    return jsonify(payload), 200


@accounts_bp.route("/me", methods=["PATCH"])
@require_auth
def update_my_account():
    acct = get_or_create_account(g.user_id)
    data = request.get_json() or {}

    if "username" in data:
        new_username = (data.get("username") or "").strip()
        if len(new_username) < 2 or len(new_username) > 64:
            return jsonify({"error": "Username must be between 2 and 64 characters"}), 400
        clash = (
            UserAccount.query
            .filter(db.func.lower(UserAccount.username) == new_username.lower(), UserAccount.id != acct.id)
            .first()
        )
        if clash:
            return jsonify({"error": "That username is already taken"}), 409
        acct.username = new_username

    if "new_password" in data and data.get("new_password"):
        current_pw = data.get("current_password") or ""
        new_pw = str(data.get("new_password"))
        if len(new_pw) < 6:
            return jsonify({"error": "New password must be at least 6 characters"}), 400
        if acct.password_hash and current_pw and not check_password_hash(acct.password_hash, current_pw):
            return jsonify({"error": "Current password is incorrect"}), 400
        acct.password_hash = generate_password_hash(new_pw)

    if "settings" in data and isinstance(data["settings"], dict):
        merged = dict(acct.settings or {})
        merged.update(data["settings"])
        acct.settings = merged

    db.session.commit()
    payload = acct.to_dict()
    payload["email"] = getattr(g, "user_email", None)
    return jsonify({"message": "Account updated", "account": payload}), 200
