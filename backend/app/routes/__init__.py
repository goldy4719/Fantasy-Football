# backend/app/routes/__init__.py
from app.routes.accounts import accounts_bp
from app.routes.leagues import leagues_bp
from app.routes.matchup import matchups_bp
from app.routes.teams import teams_bp
from app.routes.trivia import trivia_bp
from app.routes.admin import admin_bp
from app.routes.nfl_data import nfl_bp

__all__ = [
    "accounts_bp",
    "leagues_bp",
    "matchups_bp",
    "teams_bp",
    "trivia_bp",
    "admin_bp",
    "nfl_bp",
]
