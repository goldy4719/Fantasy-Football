# backend/app/routes/matchup.py
import uuid
from flask import Blueprint, jsonify, request, g
from app.auth import require_auth
from app.models import League, LeagueState, Matchup, Team
from app.services.scoring_engine import serialize_matchup_detail

matchups_bp = Blueprint("matchups", __name__, url_prefix="/api/v1/matchups")


@matchups_bp.route("/current", methods=["GET"])
@require_auth
def get_current_matchup():
    """
    Retrieves the current week's (or requested ?week=) matchup and player performances
    for the authenticated user's team (optionally scoped by ?league_id=).
    """
    league_id = request.args.get("league_id")
    requested_week = request.args.get("week", type=int)
    uid = uuid.UUID(g.user_id)

    league = League.query.filter_by(id=league_id).first() if league_id else None
    if league_id and not league:
        return jsonify({"error": "League not found"}), 404

    if league:
        current_week = requested_week or league.current_week
        user_team = Team.query.filter_by(league_id=league.id, user_id=uid).first()
        if not user_team:
            return jsonify({"error": "You do not have a team in this league"}), 404
        matchup = Matchup.query.filter(
            Matchup.league_id == league.id,
            Matchup.week == current_week,
            (Matchup.home_team_id == user_team.id) | (Matchup.away_team_id == user_team.id),
        ).first()
    else:
        state = LeagueState.query.order_by(LeagueState.id.desc()).first()
        current_week = requested_week or (state.current_week if state else 8)
        user_team = Team.query.filter_by(user_id=uid).first()
        if not user_team:
            user_team = Team.query.filter_by(id="team_001").first()
            if not user_team:
                return jsonify({"error": "Team not found for current user"}), 404
        matchup = Matchup.query.filter(
            Matchup.week == current_week,
            (Matchup.home_team_id == user_team.id) | (Matchup.away_team_id == user_team.id),
        ).first()

    if not matchup:
        return jsonify({
            "message": f"No matchup scheduled for {user_team.name} in Week {current_week}",
            "current_week": current_week,
            "my_team": user_team.to_dict(),
        }), 404

    detail = serialize_matchup_detail(matchup)
    detail["my_team_id"] = user_team.id
    return jsonify(detail), 200


@matchups_bp.route("/<matchup_id>", methods=["GET"])
@require_auth
def get_matchup_by_id(matchup_id):
    """Retrieves full details, coach info, rosters, and point breakdowns for any matchup ID."""
    matchup = Matchup.query.filter_by(id=matchup_id).first()
    if not matchup:
        return jsonify({"error": f"Matchup {matchup_id} not found"}), 404

    detail = serialize_matchup_detail(matchup)
    # Keep legacy keys as well for backward compatibility
    detail["matchup"] = matchup.to_dict()
    detail["performances"] = detail["home_team"]["roster"] + detail["away_team"]["roster"]
    return jsonify(detail), 200
