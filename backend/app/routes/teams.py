# backend/app/routes/teams.py
from flask import Blueprint, jsonify, request, g
from app.auth import require_auth
from app.extensions import db
from app.models import COACH_TRAITS, League, Stadium, Team
from app.services.scoring_engine import score_league_week

teams_bp = Blueprint("teams", __name__, url_prefix="/api/v1/teams")

TRIVIA_CREDIT_COST = 25  # 1 correct trivia answer = 25 pts = 1 trivia credit
TRIVIA_NEEDED_PER_BAR = 2


@teams_bp.route("/<team_id>", methods=["GET"])
@require_auth
def get_team(team_id):
    team = Team.query.filter_by(id=team_id).first()
    if not team:
        return jsonify({"error": f"Team {team_id} not found"}), 404
    stadium = Stadium.query.filter_by(team_id=team.id).first()
    return jsonify({
        **team.to_dict(),
        "stadium": stadium.to_dict() if stadium else None,
    }), 200


@teams_bp.route("/<team_id>", methods=["PATCH"])
@require_auth
def update_team(team_id):
    """
    Allows a team owner (or their league manager) to rename their team/stadium,
    and set their coaching style ONCE if not yet chosen.
    """
    team = Team.query.filter_by(id=team_id).first()
    if not team:
        return jsonify({"error": f"Team {team_id} not found"}), 404

    league = League.query.filter_by(id=team.league_id).first() if team.league_id else None
    is_owner = team.user_id is None or str(team.user_id) == str(g.user_id)
    is_admin = bool(league and str(league.admin_user_id) == str(g.user_id))
    if not (is_owner or is_admin):
        return jsonify({"error": "You do not have permission to edit this team"}), 403

    data = request.get_json() or {}
    if "name" in data:
        new_name = (data.get("name") or "").strip()
        if not new_name:
            return jsonify({"error": "Team name cannot be empty"}), 400
        team.name = new_name[:100]

    if "stadium_name" in data:
        new_st = (data.get("stadium_name") or "").strip()
        stadium = Stadium.query.filter_by(team_id=team.id).first()
        if stadium and new_st:
            stadium.stadium_name = new_st[:100]

    if "coach_trait" in data and data.get("coach_trait"):
        if team.resolved_coach_trait():
            return jsonify({"error": "Coach has already been chosen for this team and cannot be changed"}), 400
        trait = str(data["coach_trait"]).strip().lower()
        if trait not in COACH_TRAITS:
            return jsonify({"error": f"Invalid coach_trait '{trait}'"}), 400
        team.coach_trait = trait
        team.coach_style_id = COACH_TRAITS[trait]["style_id"]

    db.session.commit()

    if league:
        score_league_week(league, league.current_week, finalize=False)

    stadium = Stadium.query.filter_by(team_id=team.id).first()
    return jsonify({
        "message": "Team updated",
        "team": team.to_dict(),
        "stadium": stadium.to_dict() if stadium else None,
    }), 200


@teams_bp.route("/<team_id>/stadium", methods=["GET"])
@require_auth
def get_team_stadium(team_id):
    """Returns stadium bonus (0/2 trivia), player attrition shield (0/2 trivia), and available trivia credits."""
    team = Team.query.filter_by(id=team_id).first()
    if not team:
        return jsonify({"error": f"Team {team_id} not found"}), 404

    stadium = Stadium.query.filter_by(team_id=team.id).first()
    if not stadium:
        stadium = Stadium(
            team_id=team.id,
            stadium_name=f"{team.name} Arena",
            stadium_quality=50,
            player_attrition=0.20,
            stadium_trivia_progress=0,
            attrition_trivia_progress=0,
        )
        db.session.add(stadium)
        db.session.commit()

    return jsonify({
        **stadium.to_dict(),
        "team_name": team.name,
        "upgrade_points": team.upgrade_points,
        "trivia_credits": team.upgrade_points // TRIVIA_CREDIT_COST,
        "points_per_credit": TRIVIA_CREDIT_COST,
    }), 200


@teams_bp.route("/<team_id>/stadium/upgrade", methods=["POST"])
@require_auth
def upgrade_stadium(team_id):
    """
    Applies 1 earned trivia credit (25 pts) toward either:
      - STADIUM_BONUS (or TURF): 2 trivia questions earn the +5% Stadium Bonus.
      - ATTRITION_SHIELD (or MEDICAL/FACILITIES): 2 trivia questions activate the
        Player Attrition Shield to fend off losing points (-5% penalty prevented).
    """
    team = Team.query.filter_by(id=team_id).first()
    if not team:
        return jsonify({"error": f"Team {team_id} not found"}), 404

    stadium = Stadium.query.filter_by(team_id=team.id).first()
    if not stadium:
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

    data = request.get_json() or {}
    upgrade_type = str(data.get("upgrade_type", "STADIUM_BONUS")).upper()
    cost = int(data.get("points_to_spend", TRIVIA_CREDIT_COST))

    if upgrade_type in ("STADIUM_BONUS", "TURF"):
        if (stadium.stadium_trivia_progress or 0) >= TRIVIA_NEEDED_PER_BAR:
            return jsonify({"error": "Stadium Bonus is already active (2/2 trivia questions earned)"}), 400
    elif upgrade_type in ("ATTRITION_SHIELD", "MEDICAL", "FACILITIES"):
        if (stadium.attrition_trivia_progress or 0) >= TRIVIA_NEEDED_PER_BAR:
            return jsonify({"error": "Attrition Shield is already active (2/2 trivia questions earned)"}), 400
    else:
        return jsonify({"error": f"Unknown upgrade_type '{upgrade_type}'"}), 400

    if team.upgrade_points < cost:
        return jsonify({
            "error": f"Not enough trivia points ({team.upgrade_points}/{cost}). Answer Daily Trivia correctly to earn 25 pts (1 trivia credit).",
            "current_points": team.upgrade_points,
            "required_points": cost,
        }), 400

    if upgrade_type in ("STADIUM_BONUS", "TURF"):
        stadium.stadium_trivia_progress = min(TRIVIA_NEEDED_PER_BAR, (stadium.stadium_trivia_progress or 0) + 1)
        stadium.stadium_quality = min(100, 50 + 25 * stadium.stadium_trivia_progress)
        label = "Stadium Bonus"
    else:
        stadium.attrition_trivia_progress = min(TRIVIA_NEEDED_PER_BAR, (stadium.attrition_trivia_progress or 0) + 1)
        stadium.player_attrition = round(max(0.05, 0.20 - 0.075 * stadium.attrition_trivia_progress), 3)
        label = "Player Attrition Shield"

    team.upgrade_points -= cost
    db.session.commit()

    # Re-score current week matchup so newly unlocked bonus/shield reflects immediately
    if team.league_id:
        league = League.query.filter_by(id=team.league_id).first()
        if league:
            score_league_week(league, league.current_week, finalize=False)

    return jsonify({
        "message": f"Applied 1 trivia credit toward {label}",
        "remaining_points": team.upgrade_points,
        "trivia_credits": team.upgrade_points // TRIVIA_CREDIT_COST,
        "stadium": stadium.to_dict(),
    }), 200
