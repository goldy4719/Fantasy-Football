# backend/app/routes/nfl_data.py
import os
import uuid
from datetime import datetime, timezone
from flask import Blueprint, jsonify, request, g

from app.auth import require_auth
from app.extensions import db
from app.models import ApiCache, League, LeagueState, Player, PlayerWeeklyStats
from app.services.scoring_engine import deduplicate_players_in_db
from app.services.tank01_service import (
    Tank01APIError,
    Tank01ConfigError,
    Tank01QuotaExceededError,
    Tank01Service,
)

nfl_bp = Blueprint("nfl", __name__, url_prefix="/api/v1/nfl")


def _parse_bool(value: str | None) -> bool:
    return str(value or "").lower() in ("1", "true", "yes")


def _is_admin_or_dev() -> bool:
    if os.getenv("ALLOW_AUTH_BYPASS", "false").lower() == "true":
        return True
    try:
        uid = uuid.UUID(str(g.user_id))
    except (ValueError, AttributeError):
        return False
    return League.query.filter_by(admin_user_id=uid).first() is not None


def _resolve_week_context(league_id: str | None):
    if league_id:
        league = League.query.filter_by(id=league_id).first()
        if league:
            return league.current_week, league.season
    state = LeagueState.query.order_by(LeagueState.id.desc()).first()
    return (state.current_week if state else 1), (state.season if state else 2026)


@nfl_bp.route("/players", methods=["GET"])
@require_auth
def list_players():
    """
    Query synced NFL players from Supabase PostgreSQL.
    Supports filters: ?position=QB&team=KC&search=Mahomes&limit=50&offset=0
    """
    position = request.args.get("position")
    team = request.args.get("team")
    search = request.args.get("search")
    limit = min(int(request.args.get("limit", 50)), 250)
    offset = max(int(request.args.get("offset", 0)), 0)

    query = Player.query
    if position:
        query = query.filter(Player.position == position.upper())
    if team:
        query = query.filter(Player.nfl_team == team.upper())
    if search:
        query = query.filter(Player.name.ilike(f"%{search}%"))

    total = query.count()
    raw_players = query.order_by(Player.name.asc()).offset(offset).limit(limit * 3).all()

    seen_keys: set[tuple[str, str]] = set()
    unique_players = []
    for p in raw_players:
        pos = (p.position or "").strip().upper()
        if pos == "PK":
            pos = "K"
        elif pos in ("DST", "D/ST"):
            pos = "DEF"
        key = ((p.name or "").strip().lower(), pos)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        unique_players.append(p)
        if len(unique_players) >= limit:
            break

    return jsonify({
        "total": total,
        "limit": limit,
        "offset": offset,
        "players": [p.to_dict() for p in unique_players],
    }), 200


@nfl_bp.route("/deduplicate-players", methods=["POST"])
@require_auth
def deduplicate_players_route():
    """Admin-only: merges duplicate player rows by (name, position) while preserving rosters & stats."""
    if not _is_admin_or_dev():
        return jsonify({"error": "Only league managers can deduplicate players"}), 403
    result = deduplicate_players_in_db()
    return jsonify({"message": "Player deduplication complete", **result}), 200


@nfl_bp.route("/sync/players", methods=["POST"])
@require_auth
def sync_players():
    """Admin-only: fetches Tank01 player list (cached in api_cache) and upserts into players."""
    if not _is_admin_or_dev():
        return jsonify({"error": "Only league managers can sync NFL data"}), 403

    force = _parse_bool(request.args.get("force"))
    service = Tank01Service()
    try:
        result = service.sync_players_to_db(force_refresh=force)
        return jsonify({"message": "Players synced", **result}), 200
    except Tank01QuotaExceededError as exc:
        return jsonify({"error": "Monthly Quota Limit Reached", "message": str(exc)}), 429
    except Tank01ConfigError as exc:
        return jsonify({"error": "Configuration Error", "message": str(exc)}), 503
    except Tank01APIError as exc:
        return jsonify({"error": "Upstream API Error", "message": str(exc)}), 502


@nfl_bp.route("/games", methods=["GET"])
@require_auth
def get_games():
    """
    Returns NFL games for a given week/season using Supabase SQL cache.
    Past weeks (week < current_week) or ?db_only=true NEVER call RapidAPI.
    """
    league_id = request.args.get("league_id")
    active_week, active_season = _resolve_week_context(league_id)
    week = request.args.get("week", type=int) or active_week
    season = request.args.get("season", type=int) or active_season
    season_type = request.args.get("season_type", default="reg")
    force = _parse_bool(request.args.get("force"))
    db_only = _parse_bool(request.args.get("db_only")) or (week < active_week)

    service = Tank01Service()
    try:
        payload, cache_hit = service.get_games_for_week(
            week=week,
            season=season,
            season_type=season_type,
            force_refresh=False if db_only else force,
            cache_only=db_only,
        )
        return jsonify({
            "week": week,
            "season": season,
            "cache_hit": cache_hit,
            "db_only": db_only,
            "games": payload.get("body", []),
        }), 200
    except Tank01QuotaExceededError as exc:
        return jsonify({"error": "Monthly Quota Limit Reached", "message": str(exc)}), 429
    except Tank01ConfigError as exc:
        return jsonify({"error": "Configuration Error", "message": str(exc)}), 503
    except Tank01APIError as exc:
        return jsonify({"error": "Upstream API Error", "message": str(exc)}), 502


@nfl_bp.route("/boxscore/<game_id>", methods=["GET"])
@require_auth
def get_boxscore(game_id):
    """Returns a game's raw box score stats using Supabase SQL cache (fantasyPoints=false)."""
    force = _parse_bool(request.args.get("force"))
    db_only = _parse_bool(request.args.get("db_only"))
    service = Tank01Service()
    try:
        payload, cache_hit = service.get_box_score(
            game_id=game_id,
            fantasy_points=False,
            force_refresh=False if db_only else force,
            cache_only=db_only,
        )
        return jsonify({
            "game_id": game_id,
            "cache_hit": cache_hit,
            "db_only": db_only,
            "boxscore": payload.get("body", {}),
        }), 200
    except Tank01QuotaExceededError as exc:
        return jsonify({"error": "Monthly Quota Limit Reached", "message": str(exc)}), 429
    except Tank01ConfigError as exc:
        return jsonify({"error": "Configuration Error", "message": str(exc)}), 503
    except Tank01APIError as exc:
        return jsonify({"error": "Upstream API Error", "message": str(exc)}), 502


@nfl_bp.route("/sync/week/<int:week>", methods=["POST"])
@require_auth
def sync_week_stats(week):
    """
    Admin-only: syncs raw box score stats for a week into player_weekly_stats
    and computes base fantasy points strictly in our backend.
    """
    if not _is_admin_or_dev():
        return jsonify({"error": "Only league managers can sync weekly NFL stats"}), 403

    _, active_season = _resolve_week_context(request.args.get("league_id"))
    season = request.args.get("season", type=int) or active_season
    force = _parse_bool(request.args.get("force"))

    service = Tank01Service()
    try:
        result = service.sync_week_stats_to_db(week=week, season=season, force_refresh=force)
        return jsonify({"message": f"Week {week} stats synced", **result}), 200
    except Tank01QuotaExceededError as exc:
        return jsonify({"error": "Monthly Quota Limit Reached", "message": str(exc)}), 429
    except Tank01ConfigError as exc:
        return jsonify({"error": "Configuration Error", "message": str(exc)}), 503
    except Tank01APIError as exc:
        return jsonify({"error": "Upstream API Error", "message": str(exc)}), 502


@nfl_bp.route("/stats/week/<int:week>", methods=["GET"])
@require_auth
def get_week_stats(week):
    """Reads synced player weekly stats from Supabase SQL without hitting RapidAPI."""
    _, active_season = _resolve_week_context(request.args.get("league_id"))
    season = request.args.get("season", type=int) or active_season
    position = request.args.get("position")
    player_id = request.args.get("player_id")
    limit = min(int(request.args.get("limit", 100)), 500)

    query = (
        db.session.query(PlayerWeeklyStats, Player)
        .join(Player, PlayerWeeklyStats.player_id == Player.id)
        .filter(PlayerWeeklyStats.week == week, PlayerWeeklyStats.season == season)
    )
    if position:
        query = query.filter(Player.position == position.upper())
    if player_id:
        query = query.filter(PlayerWeeklyStats.player_id == player_id)

    rows = query.order_by(PlayerWeeklyStats.fantasy_points.desc()).limit(limit).all()

    return jsonify({
        "season": season,
        "week": week,
        "count": len(rows),
        "stats": [
            {
                **stat.to_dict(),
                "player_name": player.name,
                "position": player.position,
                "nfl_team": player.nfl_team,
            }
            for stat, player in rows
        ],
    }), 200


@nfl_bp.route("/cache/stats", methods=["GET"])
@require_auth
def get_cache_stats():
    """Inspects Supabase api_cache entries, expiration status, and monthly RapidAPI quota."""
    entries = ApiCache.query.order_by(ApiCache.fetched_at.desc()).all()
    active = sum(1 for e in entries if not e.is_expired())
    return jsonify({
        "monthly_usage": Tank01Service().get_monthly_usage(),
        "total_entries": len(entries),
        "active_entries": active,
        "expired_entries": len(entries) - active,
        "entries": [e.to_dict() for e in entries],
    }), 200


@nfl_bp.route("/cache", methods=["DELETE"])
@require_auth
def clear_cache():
    """Admin-only: clears expired cache entries, or all entries if ?all=true."""
    if not _is_admin_or_dev():
        return jsonify({"error": "Only league managers can clear the API cache"}), 403

    clear_all = _parse_bool(request.args.get("all"))
    if clear_all:
        deleted = ApiCache.query.delete()
    else:
        now = datetime.now(timezone.utc)
        deleted = ApiCache.query.filter(ApiCache.expires_at <= now).delete()
    db.session.commit()
    return jsonify({"deleted": deleted, "cleared_all": clear_all}), 200
