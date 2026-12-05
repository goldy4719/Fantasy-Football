# backend/app/routes/leagues.py
from __future__ import annotations

import random
import uuid
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request, g

from app.auth import require_auth
from app.extensions import db
from app.models import (
    COACH_TRAITS,
    DEFAULT_MULTIPLIERS,
    ROSTER_SLOTS,
    SLOT_MAP,
    ActiveNflGame,
    League,
    LeagueMember,
    Matchup,
    Player,
    PlayerWeeklyStats,
    RosterSlot,
    Stadium,
    Team,
    UserAccount,
)
from app.routes.accounts import get_or_create_account
from app.services.scoring_engine import (
    deduplicate_players_in_db,
    ensure_demo_players_seeded,
    generate_league_schedule,
    score_league_week,
)
from app.services.tank01_service import Tank01Service

leagues_bp = Blueprint("leagues", __name__, url_prefix="/api/v1/leagues")

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _random_id(prefix: str) -> str:
    return f"{prefix}-" + "".join(random.choice(_CODE_ALPHABET) for _ in range(6))


def _is_league_admin(league: League, user_id_str: str) -> bool:
    return str(league.admin_user_id) == str(user_id_str)


def _create_team_for_member(
    league: League,
    user_id: uuid.UUID | None,
    team_name: str,
    coach_trait: str | None,
) -> Team:
    trait_info = COACH_TRAITS.get(coach_trait) if coach_trait else None
    team_id = f"t_{uuid.uuid4().hex[:10]}"
    team = Team(
        id=team_id,
        league_id=league.id,
        user_id=user_id,
        name=team_name.strip() or "My Team",
        coach_style_id=trait_info["style_id"] if trait_info else 0,
        coach_trait=trait_info["id"] if trait_info else None,
        upgrade_points=50,
    )
    db.session.add(team)
    db.session.flush()

    stadium = Stadium(
        team_id=team.id,
        stadium_name=f"{team.name} Arena",
        stadium_quality=50,
        player_attrition=0.20,
        stadium_trivia_progress=0,
        attrition_trivia_progress=0,
    )
    db.session.add(stadium)
    db.session.flush()
    return team


@leagues_bp.route("", methods=["GET"])
@require_auth
def list_my_leagues():
    """Returns all leagues where the current user is admin, an accepted member, or has a pending invite."""
    acct = get_or_create_account(g.user_id)
    uid = uuid.UUID(g.user_id)

    # Link any invites sent to this user's player_id before they logged in
    LeagueMember.query.filter_by(player_code=acct.player_id, user_id=None).update({"user_id": uid})
    db.session.commit()

    memberships = LeagueMember.query.filter(
        (LeagueMember.user_id == uid) | (LeagueMember.player_code == acct.player_id)
    ).all()
    member_by_league = {m.league_id: m for m in memberships}

    admin_leagues = League.query.filter_by(admin_user_id=uid).all()
    league_ids = set(member_by_league.keys()) | {l.id for l in admin_leagues}

    if not league_ids:
        return jsonify({"account": acct.to_dict(), "leagues": []}), 200

    leagues = League.query.filter(League.id.in_(league_ids)).order_by(League.created_at.desc()).all()
    result = []
    for league in leagues:
        mem = member_by_league.get(league.id)
        team = mem.team if mem and mem.team else Team.query.filter_by(league_id=league.id, user_id=uid).first()
        all_members = LeagueMember.query.filter_by(league_id=league.id).all()
        accepted_count = sum(1 for m in all_members if m.status == "ACCEPTED")
        pending_count = sum(1 for m in all_members if m.status == "PENDING")

        membership_status = mem.status if mem else ("ACCEPTED" if _is_league_admin(league, g.user_id) else "PENDING")
        result.append({
            **league.to_dict(),
            "is_admin": _is_league_admin(league, g.user_id),
            "membership_status": membership_status,
            "team_id": team.id if team else None,
            "team_name": team.name if team else None,
            "coach": team.coach_info() if team else None,
            "needs_coach_selection": bool(team and not team.resolved_coach_trait()),
            "accepted_count": accepted_count,
            "pending_count": pending_count,
        })

    return jsonify({"account": acct.to_dict(), "leagues": result}), 200


@leagues_bp.route("", methods=["POST"])
@require_auth
def create_league():
    """Creates a new league, adds creator as admin + accepted team owner, and generates schedule."""
    acct = get_or_create_account(g.user_id)
    uid = uuid.UUID(g.user_id)
    data = request.get_json() or {}

    league_name = (data.get("name") or "").strip() or "My New League"
    team_name = (data.get("team_name") or "").strip() or f"{acct.username}'s Squad"
    coach_trait = (data.get("coach_trait") or "").strip().lower() or None

    if coach_trait and coach_trait not in COACH_TRAITS:
        return jsonify({"error": f"Invalid coach_trait '{coach_trait}'"}), 400

    league_id = _random_id("L")
    while League.query.filter_by(id=league_id).first():
        league_id = _random_id("L")

    league = League(
        id=league_id,
        name=league_name,
        admin_user_id=uid,
        current_week=1,
        season=int(data.get("season") or 2026),
        is_active=True,
        multipliers=dict(DEFAULT_MULTIPLIERS),
    )
    db.session.add(league)
    db.session.flush()

    team = _create_team_for_member(league, uid, team_name, coach_trait)

    member = LeagueMember(
        league_id=league.id,
        user_id=uid,
        player_code=acct.player_id,
        status="ACCEPTED",
        team_id=team.id,
        accepted_at=datetime.now(timezone.utc),
    )
    db.session.add(member)
    db.session.commit()

    # Generate randomized schedule (will populate once >= 2 teams exist)
    generate_league_schedule(league)

    return jsonify({
        "league": {
            **league.to_dict(),
            "is_admin": True,
            "membership_status": "ACCEPTED",
            "team_id": team.id,
            "team_name": team.name,
            "coach": team.coach_info(),
            "needs_coach_selection": not bool(team.resolved_coach_trait()),
            "accepted_count": 1,
            "pending_count": 0,
        },
        "team": team.to_dict(),
    }), 201


@leagues_bp.route("/<league_id>", methods=["GET"])
@require_auth
def get_league_detail(league_id):
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404

    members = (
        LeagueMember.query.filter_by(league_id=league.id)
        .order_by(LeagueMember.created_at.asc())
        .all()
    )
    matchup_count = Matchup.query.filter_by(league_id=league.id).count()
    active_nfl_games = [
        g_row.to_dict()
        for g_row in ActiveNflGame.query.order_by(ActiveNflGame.game_id.asc()).all()
    ]
    synced_weeks = sorted(
        row[0]
        for row in db.session.query(PlayerWeeklyStats.week)
        .filter_by(season=league.season)
        .distinct()
        .all()
    )

    return jsonify({
        **league.to_dict(),
        "is_admin": _is_league_admin(league, g.user_id),
        "members": [m.to_dict() for m in members],
        "matchup_count": matchup_count,
        "roster_slots": ROSTER_SLOTS,
        "active_nfl_games": active_nfl_games,
        "synced_weeks": synced_weeks,
        "monthly_usage": Tank01Service().get_monthly_usage(),
    }), 200


@leagues_bp.route("/<league_id>", methods=["PATCH"])
@require_auth
def update_league(league_id):
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404
    if not _is_league_admin(league, g.user_id):
        return jsonify({"error": "Only the league manager can update league settings"}), 403

    data = request.get_json() or {}
    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name:
            return jsonify({"error": "League name cannot be empty"}), 400
        league.name = name

    if "season" in data and data["season"] is not None:
        try:
            season_val = int(data["season"])
            if not (2020 <= season_val <= 2030):
                return jsonify({"error": "Season must be between 2020 and 2030"}), 400
            league.season = season_val
            Matchup.query.filter_by(league_id=league.id).filter(Matchup.status != "FINAL").update(
                {"season": season_val}, synchronize_session=False
            )
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid season year"}), 400

    if "multipliers" in data and isinstance(data["multipliers"], dict):
        updated = dict(league.multipliers or DEFAULT_MULTIPLIERS)
        for pos in DEFAULT_MULTIPLIERS:
            if pos in data["multipliers"]:
                try:
                    val = float(data["multipliers"][pos])
                    updated[pos] = round(min(5.0, max(0.0, val)), 2)
                except (TypeError, ValueError):
                    pass
        league.multipliers = updated

    db.session.commit()
    score_league_week(league, league.current_week, finalize=False)

    return jsonify({"message": "League updated", "league": league.to_dict()}), 200


@leagues_bp.route("/<league_id>", methods=["DELETE"])
@require_auth
def delete_league(league_id):
    """Admin-only: permanently deletes a league and all its members, teams, rosters, and matchups."""
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404
    if not _is_league_admin(league, g.user_id):
        return jsonify({"error": "Only the league manager can delete this league"}), 403

    league_name = league.name
    RosterSlot.query.filter_by(league_id=league.id).delete(synchronize_session=False)
    db.session.flush()
    db.session.delete(league)
    db.session.commit()

    return jsonify({"message": f"Deleted league '{league_name}'"}), 200


@leagues_bp.route("/<league_id>/invites", methods=["POST"])
@require_auth
def invite_player(league_id):
    """League manager adds a player by Player ID (P-XXXXXX) or username; status starts as PENDING."""
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404
    if not _is_league_admin(league, g.user_id):
        return jsonify({"error": "Only the league manager can invite players"}), 403

    data = request.get_json() or {}
    identifier = (data.get("player_id") or data.get("identifier") or "").strip()
    if not identifier:
        return jsonify({"error": "Enter a Player ID (e.g. P-ABC123) or username"}), 400

    # Resolve by player_id first, then by username
    target_acct = UserAccount.query.filter_by(player_id=identifier.upper()).first()
    if not target_acct:
        target_acct = UserAccount.query.filter(db.func.lower(UserAccount.username) == identifier.lower()).first()

    if target_acct:
        player_code = target_acct.player_id
        target_user_id = target_acct.id
    else:
        code = identifier.upper()
        if not code.startswith("P-") or len(code) != 8:
            return jsonify({"error": "User not found. Enter an existing username or a Player ID like P-ABC123."}), 400
        player_code = code
        target_user_id = None

    if target_user_id and str(target_user_id) == str(league.admin_user_id):
        return jsonify({"error": "You are already in this league as manager"}), 400

    existing = LeagueMember.query.filter_by(league_id=league.id, player_code=player_code).first()
    if existing:
        return jsonify({"error": f"{player_code} is already in this league ({existing.status})"}), 409

    member = LeagueMember(
        league_id=league.id,
        user_id=target_user_id,
        player_code=player_code,
        status="PENDING",
    )
    db.session.add(member)
    db.session.commit()

    return jsonify({"message": "Invite sent (pending acceptance)", "member": member.to_dict()}), 201


@leagues_bp.route("/<league_id>/members/<int:member_id>", methods=["DELETE"])
@require_auth
def remove_member(league_id, member_id):
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404
    if not _is_league_admin(league, g.user_id):
        return jsonify({"error": "Only the league manager can remove players"}), 403

    member = LeagueMember.query.filter_by(id=member_id, league_id=league.id).first()
    if not member:
        return jsonify({"error": "Member not found"}), 404
    if member.user_id and str(member.user_id) == str(league.admin_user_id):
        return jsonify({"error": "Cannot remove the league manager"}), 400

    team = member.team
    db.session.delete(member)
    if team:
        db.session.delete(team)
    db.session.commit()

    generate_league_schedule(league, replace_future_only=True)
    return jsonify({"message": "Member removed"}), 200


@leagues_bp.route("/<league_id>/accept", methods=["POST"])
@require_auth
def accept_invite(league_id):
    """Player accepts a pending invite, choosing their Team Name and one-time Coaching Style."""
    acct = get_or_create_account(g.user_id)
    uid = uuid.UUID(g.user_id)
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404

    member = LeagueMember.query.filter(
        LeagueMember.league_id == league.id,
        (LeagueMember.user_id == uid) | (LeagueMember.player_code == acct.player_id),
    ).first()
    if not member:
        return jsonify({"error": "No invite found for this league"}), 404
    if member.status == "ACCEPTED":
        return jsonify({"error": "Invite already accepted", "team": member.team.to_dict() if member.team else None}), 400

    data = request.get_json() or {}
    team_name = (data.get("team_name") or "").strip()
    coach_trait = (data.get("coach_trait") or "").strip().lower()

    if not team_name:
        return jsonify({"error": "Team name is required"}), 400
    if coach_trait not in COACH_TRAITS:
        return jsonify({"error": "Please choose a valid coaching style (running, receiver, or qb)"}), 400

    team = _create_team_for_member(league, uid, team_name, coach_trait)

    member.user_id = uid
    member.status = "ACCEPTED"
    member.team_id = team.id
    member.accepted_at = datetime.now(timezone.utc)
    db.session.commit()

    # Regenerate upcoming schedule so the new team is included right away
    generate_league_schedule(league, replace_future_only=True)
    score_league_week(league, league.current_week, finalize=False)

    return jsonify({
        "message": f"Joined {league.name}!",
        "member": member.to_dict(),
        "team": team.to_dict(),
    }), 200


@leagues_bp.route("/<league_id>/decline", methods=["POST"])
@require_auth
def decline_invite(league_id):
    acct = get_or_create_account(g.user_id)
    uid = uuid.UUID(g.user_id)
    member = LeagueMember.query.filter(
        LeagueMember.league_id == league_id,
        LeagueMember.status == "PENDING",
        (LeagueMember.user_id == uid) | (LeagueMember.player_code == acct.player_id),
    ).first()
    if not member:
        return jsonify({"error": "No pending invite found"}), 404
    db.session.delete(member)
    db.session.commit()
    return jsonify({"message": "Invite declined"}), 200


@leagues_bp.route("/<league_id>/teams/<team_id>/roster", methods=["GET"])
@require_auth
def get_team_roster(league_id, team_id):
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404

    team = Team.query.filter_by(id=team_id, league_id=league.id).first()
    if not team:
        return jsonify({"error": "Team not found in this league"}), 404

    slots_db = RosterSlot.query.filter_by(league_id=league.id, team_id=team.id).all()
    by_code = {s.slot_code: s for s in slots_db}

    slots = []
    for meta in ROSTER_SLOTS:
        entry = by_code.get(meta["code"])
        slots.append({
            **meta,
            "player_id": entry.player_id if entry else None,
            "player": entry.player.to_dict() if entry and entry.player else None,
        })

    taken_rows = RosterSlot.query.filter_by(league_id=league.id).all()
    taken_map = {
        r.player_id: {
            "team_id": r.team_id,
            "team_name": r.team.name if r.team else r.team_id,
            "slot_code": r.slot_code,
        }
        for r in taken_rows
    }

    return jsonify({
        "league_id": league.id,
        "team": team.to_dict(),
        "slots": slots,
        "taken_players": taken_map,
    }), 200


@leagues_bp.route("/<league_id>/teams/<team_id>/roster", methods=["PUT"])
@require_auth
def set_team_roster_slot(league_id, team_id):
    """
    League manager assigns or clears a player in a specific roster slot.
    Enforces that the player is not already rostered on any team in this league.
    Payload: { "slot_code": "QB", "player_id": "p_qb_1" | null }
    """
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404
    if not _is_league_admin(league, g.user_id):
        return jsonify({"error": "Only the league manager can edit rosters"}), 403

    team = Team.query.filter_by(id=team_id, league_id=league.id).first()
    if not team:
        return jsonify({"error": "Team not found in this league"}), 404

    member = LeagueMember.query.filter_by(league_id=league.id, team_id=team.id).first()
    if member and member.status != "ACCEPTED":
        return jsonify({"error": "Cannot edit roster until player accepts invite"}), 400

    data = request.get_json() or {}
    slot_code = (data.get("slot_code") or "").upper()
    player_id = data.get("player_id")

    if slot_code not in SLOT_MAP:
        return jsonify({"error": f"Invalid slot_code '{slot_code}'"}), 400

    existing_in_slot = RosterSlot.query.filter_by(
        league_id=league.id, team_id=team.id, slot_code=slot_code
    ).first()

    # Clear slot if player_id is empty/None
    if not player_id:
        if existing_in_slot:
            db.session.delete(existing_in_slot)
            db.session.commit()
            score_league_week(league, league.current_week, finalize=False)
        return jsonify({"message": f"Cleared {slot_code} slot"}), 200

    player = Player.query.filter_by(id=player_id).first()
    if not player:
        return jsonify({"error": "Player not found"}), 404

    # Validate position eligibility for slot
    eligible = SLOT_MAP[slot_code]["eligible"]
    if (player.position or "").upper() not in eligible:
        return jsonify({
            "error": f"{player.name} ({player.position}) is not eligible for {slot_code} ({'/'.join(eligible)})"
        }), 400

    # Check if player (or another duplicate row with same name+position) is already rostered in this league
    conflict = RosterSlot.query.filter_by(league_id=league.id, player_id=player.id).first()
    if conflict and (conflict.team_id != team.id or conflict.slot_code != slot_code):
        owner_name = conflict.team.name if conflict.team else conflict.team_id
        return jsonify({
            "error": f"{player.name} is already rostered on {owner_name} ({conflict.slot_code})"
        }), 409

    target_key = ((player.name or "").strip().lower(), (player.position or "").strip().upper())
    for rs in RosterSlot.query.filter_by(league_id=league.id).all():
        if rs.team_id == team.id and rs.slot_code == slot_code:
            continue
        if rs.player and ((rs.player.name or "").strip().lower(), (rs.player.position or "").strip().upper()) == target_key:
            owner_name = rs.team.name if rs.team else rs.team_id
            return jsonify({
                "error": f"{player.name} is already rostered on {owner_name} ({rs.slot_code})"
            }), 409

    if existing_in_slot:
        existing_in_slot.player_id = player.id
    else:
        db.session.add(RosterSlot(
            league_id=league.id,
            team_id=team.id,
            slot_code=slot_code,
            player_id=player.id,
        ))

    db.session.commit()
    score_league_week(league, league.current_week, finalize=False)

    return jsonify({
        "message": f"Assigned {player.name} to {slot_code}",
        "slot_code": slot_code,
        "player": player.to_dict(),
    }), 200


@leagues_bp.route("/<league_id>/available-players", methods=["GET"])
@require_auth
def search_available_players(league_id):
    """Searches NFL players for a slot and annotates whether each player is already rostered in this league."""
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404

    ensure_demo_players_seeded()

    slot_code = (request.args.get("slot") or "").upper()
    search = (request.args.get("search") or "").strip()
    limit = min(int(request.args.get("limit", 30)), 100)

    query = Player.query
    if slot_code and slot_code in SLOT_MAP:
        query = query.filter(db.func.upper(Player.position).in_(SLOT_MAP[slot_code]["eligible"]))
    if search:
        query = query.filter(
            (Player.name.ilike(f"%{search}%"))
            | (Player.nfl_team.ilike(f"%{search}%"))
            | (Player.college.ilike(f"%{search}%"))
        )

    players = query.order_by(Player.name.asc()).limit(limit * 3).all()

    taken_rows = RosterSlot.query.filter_by(league_id=league.id).all()
    taken_by_player = {
        r.player_id: {
            "team_id": r.team_id,
            "team_name": r.team.name if r.team else r.team_id,
            "slot_code": r.slot_code,
        }
        for r in taken_rows
    }
    taken_by_key = {}
    for r in taken_rows:
        if r.player:
            k = ((r.player.name or "").strip().lower(), (r.player.position or "").strip().upper())
            taken_by_key[k] = taken_by_player[r.player_id]

    deduped_by_key: dict[tuple[str, str], dict] = {}
    for p in players:
        pos = (p.position or "").strip().upper()
        if pos == "PK":
            pos = "K"
        elif pos in ("DST", "D/ST"):
            pos = "DEF"
        key = ((p.name or "").strip().lower(), pos)
        taken = taken_by_player.get(p.id) or taken_by_key.get(key)
        candidate = {
            **p.to_dict(),
            "is_rostered": taken is not None,
            "rostered_by": taken,
        }
        existing = deduped_by_key.get(key)
        if not existing:
            deduped_by_key[key] = candidate
        else:
            # Prefer rostered entry or canonical Tank01/def_ ID
            cand_prio = (
                0 if candidate["is_rostered"] else 1,
                0 if (p.id.isdigit() or p.id.startswith("def_")) else 1,
            )
            ex_id = str(existing["id"])
            ex_prio = (
                0 if existing["is_rostered"] else 1,
                0 if (ex_id.isdigit() or ex_id.startswith("def_")) else 1,
            )
            if cand_prio < ex_prio:
                deduped_by_key[key] = candidate

    items = list(deduped_by_key.values())[:limit]

    return jsonify({"players": items}), 200


@leagues_bp.route("/<league_id>/autofill-rosters", methods=["POST"])
@require_auth
def autofill_rosters(league_id):
    """
    Admin-only: randomly fills empty roster slots (for one team or all accepted teams in the league)
    while guaranteeing no player is rostered on more than one team.
    Optional JSON payload: { "team_id": str | null, "overwrite": false }
    """
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404
    if not _is_league_admin(league, g.user_id):
        return jsonify({"error": "Only the league manager can autofill rosters"}), 403

    ensure_demo_players_seeded()
    deduplicate_players_in_db()

    data = request.get_json(silent=True) or {}
    target_team_id = data.get("team_id")
    overwrite = bool(data.get("overwrite", False))

    teams_query = Team.query.filter_by(league_id=league.id)
    if target_team_id:
        teams_query = teams_query.filter_by(id=target_team_id)
    target_teams = teams_query.all()

    if not target_teams:
        return jsonify({"error": "No matching teams found in this league"}), 404

    if overwrite:
        target_ids = [t.id for t in target_teams]
        RosterSlot.query.filter(
            RosterSlot.league_id == league.id,
            RosterSlot.team_id.in_(target_ids),
        ).delete(synchronize_session=False)
        db.session.flush()

    existing_slots = RosterSlot.query.filter_by(league_id=league.id).all()
    filled_by_team = {(r.team_id, r.slot_code) for r in existing_slots}
    used_player_ids = {r.player_id for r in existing_slots}
    used_keys: set[tuple[str, str]] = set()
    for r in existing_slots:
        if r.player:
            pos = (r.player.position or "").strip().upper()
            pos = "K" if pos == "PK" else ("DEF" if pos in ("DST", "D/ST") else pos)
            used_keys.add(((r.player.name or "").strip().lower(), pos))

    def _norm_pos(raw: str | None) -> str:
        p = (raw or "").strip().upper()
        if p == "PK":
            return "K"
        if p in ("DST", "D/ST"):
            return "DEF"
        return p

    pool_by_pos: dict[str, list[Player]] = {}
    for p in Player.query.all():
        npos = _norm_pos(p.position)
        pool_by_pos.setdefault(npos, []).append(p)
    for lst in pool_by_pos.values():
        random.shuffle(lst)

    slots_filled = 0
    teams_touched: set[str] = set()

    for team in target_teams:
        for slot_meta in ROSTER_SLOTS:
            code = slot_meta["code"]
            if (team.id, code) in filled_by_team:
                continue

            eligible = [_norm_pos(e) for e in slot_meta["eligible"]]
            candidates: list[Player] = []
            for epos in eligible:
                candidates.extend(pool_by_pos.get(epos, []))
            random.shuffle(candidates)

            picked: Player | None = None
            for cand in candidates:
                ckey = ((cand.name or "").strip().lower(), _norm_pos(cand.position))
                if cand.id in used_player_ids or ckey in used_keys:
                    continue
                picked = cand
                break

            if picked:
                db.session.add(RosterSlot(
                    league_id=league.id,
                    team_id=team.id,
                    slot_code=code,
                    player_id=picked.id,
                ))
                filled_by_team.add((team.id, code))
                used_player_ids.add(picked.id)
                used_keys.add(((picked.name or "").strip().lower(), _norm_pos(picked.position)))
                slots_filled += 1
                teams_touched.add(team.id)

    db.session.commit()
    score_league_week(league, league.current_week, finalize=False)

    return jsonify({
        "message": (
            f"Autofilled {slots_filled} roster slot(s) across {len(teams_touched)} team(s)."
            if slots_filled > 0
            else "All roster slots are already filled."
        ),
        "slots_filled": slots_filled,
        "teams_updated": len(teams_touched),
    }), 200


@leagues_bp.route("/<league_id>/schedule/randomize", methods=["POST"])
@require_auth
def randomize_schedule(league_id):
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404
    if not _is_league_admin(league, g.user_id):
        return jsonify({"error": "Only the league manager can randomize the schedule"}), 403

    data = request.get_json(silent=True) or {}
    num_weeks = min(18, max(1, int(data.get("weeks", 14))))
    created = generate_league_schedule(league, num_weeks=num_weeks, replace_future_only=True)
    score_league_week(league, league.current_week, finalize=False)

    return jsonify({
        "message": f"Randomized schedule generated ({len(created)} upcoming matchups)",
        "created_count": len(created),
    }), 200


@leagues_bp.route("/<league_id>/schedule", methods=["GET"])
@require_auth
def get_league_schedule(league_id):
    """Returns past, current, and upcoming matchups for the user's team (and full league)."""
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404

    uid = uuid.UUID(g.user_id)
    user_team = Team.query.filter_by(league_id=league.id, user_id=uid).first()

    matchups = (
        Matchup.query.filter_by(league_id=league.id)
        .order_by(Matchup.week.asc(), Matchup.id.asc())
        .all()
    )

    my_schedule = []
    all_matchups = []
    for m in matchups:
        m_dict = m.to_dict()
        all_matchups.append(m_dict)
        if user_team and (m.home_team_id == user_team.id or m.away_team_id == user_team.id):
            is_home = m.home_team_id == user_team.id
            my_score = m.home_total_score if is_home else m.away_total_score
            opp_score = m.away_total_score if is_home else m.home_total_score
            opp_team = m.away_team if is_home else m.home_team

            outcome = None
            if m.status == "FINAL" or m.week < league.current_week:
                if (my_score or 0) > (opp_score or 0):
                    outcome = "W"
                elif (my_score or 0) < (opp_score or 0):
                    outcome = "L"
                else:
                    outcome = "T"

            my_schedule.append({
                "matchup_id": m.id,
                "week": m.week,
                "status": m.status,
                "is_past": m.week < league.current_week or m.status == "FINAL",
                "is_current": m.week == league.current_week and m.status != "FINAL",
                "is_home": is_home,
                "opponent_id": opp_team.id if opp_team else None,
                "opponent_name": opp_team.name if opp_team else "Opponent",
                "my_score": round(my_score or 0.0, 2),
                "opponent_score": round(opp_score or 0.0, 2),
                "outcome": outcome,
            })

    return jsonify({
        "league_id": league.id,
        "current_week": league.current_week,
        "season": league.season,
        "team_id": user_team.id if user_team else None,
        "schedule": my_schedule,
        "all_matchups": all_matchups,
    }), 200


@leagues_bp.route("/<league_id>/sync-week", methods=["POST"])
@require_auth
def sync_league_current_week(league_id):
    """
    Admin pulls Tank01 games & raw stats for the league's current week into DB,
    replaces `nfl_games` with this week's games, computes fantasy points in backend,
    and updates the current week's matchup scores.
    """
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404
    if not _is_league_admin(league, g.user_id):
        return jsonify({"error": "Only the league manager can sync NFL week stats"}), 403

    data = request.get_json(silent=True) or {}
    force = bool(data.get("force")) or str(request.args.get("force") or "").lower() in ("1", "true", "yes")

    service = Tank01Service()
    sync_result = service.sync_week_if_configured(
        week=league.current_week,
        season=league.season,
        force_refresh=force,
    )
    score_league_week(league, league.current_week, finalize=False)

    msg = (
        f"Synced Week {league.current_week} ({league.season}) from Tank01 and updated scores."
        if sync_result.get("synced_from_tank01")
        else sync_result.get("warning") or f"Updated Week {league.current_week} scores."
    )
    return jsonify({
        "message": msg,
        "week": league.current_week,
        "season": league.season,
        "sync": sync_result,
        "monthly_usage": service.get_monthly_usage(),
    }), 200


@leagues_bp.route("/<league_id>/advance-week", methods=["POST"])
@require_auth
def advance_league_week(league_id):
    """
    Admin advances the season by 1 week ("Advance Season"):
    1. Ensures current week has Tank01 stats (if configured) and finalizes/persists all
       current-week matchup scores & weekly performances in the database for the season.
    2. Increments league.current_week and resets weekly Stadium/Attrition trivia bars.
    3. Clears old active games in `nfl_games`, pulls the new week's NFL games & raw box
       scores from Tank01, computes backend fantasy points, and populates the new week's matchups.
    """
    league = League.query.filter_by(id=league_id).first()
    if not league:
        return jsonify({"error": "League not found"}), 404
    if not _is_league_admin(league, g.user_id):
        return jsonify({"error": "Only the league manager can advance the season"}), 403

    service = Tank01Service()
    finished_week = league.current_week

    finished_week_sync = service.sync_week_if_configured(
        week=finished_week,
        season=league.season,
        force_refresh=False,
    )
    score_league_week(league, finished_week, finalize=True)

    max_week = db.session.query(db.func.max(Matchup.week)).filter_by(league_id=league.id).scalar() or 14
    league.current_week += 1
    if league.current_week > max_week:
        league.is_active = False

    # Reset weekly 2-question trivia progress bars for the new week
    league_team_ids = [t.id for t in Team.query.filter_by(league_id=league.id).all()]
    if league_team_ids:
        Stadium.query.filter(Stadium.team_id.in_(league_team_ids)).update(
            {
                "stadium_trivia_progress": 0,
                "attrition_trivia_progress": 0,
                "stadium_quality": 50,
                "player_attrition": 0.20,
            },
            synchronize_session=False,
        )

    db.session.commit()

    next_week_sync = None
    if league.is_active:
        next_week_sync = service.sync_week_if_configured(
            week=league.current_week,
            season=league.season,
            force_refresh=False,
        )
        score_league_week(league, league.current_week, finalize=False)

    if league.is_active:
        if next_week_sync and next_week_sync.get("synced_from_tank01"):
            msg = (
                f"Week {finished_week} saved to Past Games. Advanced to Week {league.current_week} "
                f"({next_week_sync.get('active_games_count', 0)} NFL games loaded & scored)."
            )
        else:
            msg = f"Week {finished_week} saved to Past Games. Advanced to Week {league.current_week} (simulated stats)."
    else:
        msg = f"Week {finished_week} finalized. Season complete!"

    return jsonify({
        "message": msg,
        "previous_week": finished_week,
        "current_week": league.current_week,
        "season": league.season,
        "is_active": league.is_active,
        "finished_week_sync": finished_week_sync,
        "next_week_sync": next_week_sync,
        "monthly_usage": service.get_monthly_usage(),
    }), 200
