# backend/app/routes/admin.py
from flask import Blueprint, jsonify, request
from app.auth import require_auth
from app.extensions import db
from app.models import League, LeagueState, Matchup
from app.services.scoring_engine import score_league_week

admin_bp = Blueprint("admin", __name__, url_prefix="/api/v1/admin")


@admin_bp.route("/league-state", methods=["GET"])
@require_auth
def get_league_state():
    """Returns current active season and week."""
    league_id = request.args.get("league_id")
    if league_id:
        league = League.query.filter_by(id=league_id).first()
        if not league:
            return jsonify({"error": "League not found"}), 404
        return jsonify({
            "league_id": league.id,
            "current_week": league.current_week,
            "season": league.season,
            "is_active": league.is_active,
        }), 200

    state = LeagueState.query.order_by(LeagueState.id.desc()).first()
    if not state:
        return jsonify({"error": "League state not initialized"}), 500
    return jsonify(state.to_dict()), 200


@admin_bp.route("/advance-week", methods=["POST"])
@require_auth
def advance_week():
    """
    Steps the league current_week forward by 1.
    Supports optional JSON body { "league_id": "L-XXXXXX" } or falls back to global LeagueState.
    """
    data = request.get_json(silent=True) or {}
    league_id = data.get("league_id")

    if league_id:
        league = League.query.filter_by(id=league_id).first()
        if not league:
            return jsonify({"error": "League not found"}), 404
        score_league_week(league, league.current_week, finalize=True)
        max_week = db.session.query(db.func.max(Matchup.week)).filter_by(league_id=league.id).scalar() or 14
        league.current_week += 1
        if league.current_week > max_week:
            league.is_active = False
        db.session.commit()
        if league.is_active:
            score_league_week(league, league.current_week, finalize=False)
        return jsonify({
            "message": f"League advanced to Week {league.current_week}",
            "current_week": league.current_week,
            "season": league.season,
            "is_active": league.is_active,
        }), 200

    state = LeagueState.query.order_by(LeagueState.id.desc()).first()
    if not state:
        return jsonify({"error": "No league state record found"}), 500

    max_week_row = db.session.query(db.func.max(Matchup.week)).scalar() or 18

    state.current_week += 1
    if state.current_week > max_week_row:
        state.is_active = False

    db.session.commit()

    return jsonify({
        "message": f"League advanced to Week {state.current_week}",
        "current_week": state.current_week,
        "season": state.season,
        "is_active": state.is_active,
    }), 200
