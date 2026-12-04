# backend/app/__init__.py
import os
from flask import Flask
from flask_cors import CORS
from dotenv import load_dotenv
from sqlalchemy import text
from app.extensions import db

load_dotenv()


def ensure_schema(app: Flask) -> None:
    """Safely ensures new tables and additive columns exist without dropping existing data."""
    with app.app_context():
        db.create_all()
        dialect = db.engine.dialect.name
        if dialect == "postgresql":
            alter_statements = [
                "ALTER TABLE teams ADD COLUMN IF NOT EXISTS league_id VARCHAR(32) REFERENCES leagues(id) ON DELETE CASCADE",
                "ALTER TABLE teams ADD COLUMN IF NOT EXISTS coach_trait VARCHAR(32)",
                "ALTER TABLE stadiums ADD COLUMN IF NOT EXISTS stadium_trivia_progress INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE stadiums ADD COLUMN IF NOT EXISTS attrition_trivia_progress INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE matchups ADD COLUMN IF NOT EXISTS league_id VARCHAR(32) REFERENCES leagues(id) ON DELETE CASCADE",
                "ALTER TABLE weekly_performances ADD COLUMN IF NOT EXISTS slot_code VARCHAR(16)",
                "ALTER TABLE weekly_performances ADD COLUMN IF NOT EXISTS score_breakdown JSONB",
                "ALTER TABLE trivia_logs ADD COLUMN IF NOT EXISTS selected_option_index INTEGER",
            ]
            for stmt in alter_statements:
                db.session.execute(text(stmt))
            db.session.commit()

        from app.services.scoring_engine import deduplicate_players_in_db
        deduplicate_players_in_db()


def create_app(test_config: dict | None = None):
    app = Flask(__name__)
    CORS(app)

    # 1. Database Configuration
    db_url = os.getenv("DATABASE_URL", "")
    app.config["SQLALCHEMY_DATABASE_URI"] = db_url
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    if test_config:
        app.config.update(test_config)

    # 2. Initialize Extensions
    db.init_app(app)

    # 3. Import and Register Blueprints
    from app.routes.accounts import accounts_bp
    from app.routes.leagues import leagues_bp
    from app.routes.matchup import matchups_bp
    from app.routes.teams import teams_bp
    from app.routes.trivia import trivia_bp
    from app.routes.admin import admin_bp
    from app.routes.nfl_data import nfl_bp

    app.register_blueprint(accounts_bp)
    app.register_blueprint(leagues_bp)
    app.register_blueprint(matchups_bp)
    app.register_blueprint(teams_bp)
    app.register_blueprint(trivia_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(nfl_bp)

    return app
