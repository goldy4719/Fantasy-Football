# backend/app/routes/trivia.py
import uuid
from datetime import datetime, timezone
from flask import Blueprint, jsonify, request, g
from app.auth import require_auth
from app.extensions import db
from app.models import TriviaQuestion, TriviaLog, Team
from app.services.scoring_engine import ensure_trivia_seeded

trivia_bp = Blueprint("trivia", __name__, url_prefix="/api/v1/trivia")


def _status_message(is_correct: bool) -> str:
    return "Trivia answered correctly today" if is_correct else "Trivia answered incorrectly today"


@trivia_bp.route("/question", methods=["GET"])
@require_auth
def get_daily_question():
    """Returns today's trivia question along with whether the current user already answered today."""
    today = datetime.now(timezone.utc).date()
    question = (
        TriviaQuestion.query.filter_by(active_date=today).first()
        or TriviaQuestion.query.order_by(TriviaQuestion.id.desc()).first()
    )
    if not question:
        question = ensure_trivia_seeded()

    uid = uuid.UUID(g.user_id)
    existing_log = TriviaLog.query.filter_by(user_id=uid, question_id=question.id).first()

    payload = {
        "id": question.id,
        "question": question.question,
        "options": question.options,
        "points_reward": question.points_reward,
        "attempted": existing_log is not None,
    }

    if existing_log is not None:
        payload.update({
            "is_correct": existing_log.is_correct,
            "selected_option_index": existing_log.selected_option_index,
            "correct_option_index": question.correct_option_index,
            "status_message": _status_message(existing_log.is_correct),
        })

    return jsonify(payload), 200


@trivia_bp.route("/submit", methods=["POST"])
@require_auth
def submit_trivia_answer():
    """Submits today's trivia answer and awards 1 trivia credit (25 pts) on a correct answer."""
    data = request.get_json() or {}
    question_id = data.get("question_id")
    selected_index = data.get("selected_option_index")

    question = TriviaQuestion.query.filter_by(id=question_id).first()
    if not question:
        return jsonify({"error": "Invalid question_id"}), 404

    if selected_index is None or not isinstance(selected_index, int):
        return jsonify({"error": "selected_option_index must be an integer"}), 400

    uid = uuid.UUID(g.user_id)
    existing_log = TriviaLog.query.filter_by(user_id=uid, question_id=question.id).first()
    if existing_log:
        return jsonify({
            "error": _status_message(existing_log.is_correct),
            "status_message": _status_message(existing_log.is_correct),
            "is_correct": existing_log.is_correct,
            "selected_option_index": existing_log.selected_option_index,
            "correct_option_index": question.correct_option_index,
            "attempted": True,
        }), 400

    is_correct = (selected_index == question.correct_option_index)
    points_awarded = question.points_reward if is_correct else 0

    log = TriviaLog(
        user_id=uid,
        question_id=question.id,
        selected_option_index=selected_index,
        is_correct=is_correct,
    )
    db.session.add(log)

    if is_correct:
        teams = Team.query.filter_by(user_id=uid).all()
        if not teams:
            fallback = Team.query.filter_by(id="team_001").first()
            if fallback:
                teams = [fallback]
        for team in teams:
            team.upgrade_points += points_awarded

    db.session.commit()

    return jsonify({
        "is_correct": is_correct,
        "points_awarded": points_awarded,
        "selected_option_index": selected_index,
        "correct_option_index": question.correct_option_index,
        "attempted": True,
        "status_message": _status_message(is_correct),
    }), 200
