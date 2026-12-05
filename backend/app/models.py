# backend/app/models.py
from datetime import datetime, timezone
from sqlalchemy.dialects.postgresql import JSONB
from app.extensions import db

JSONType = db.JSON().with_variant(JSONB, "postgresql")

DEFAULT_MULTIPLIERS = {
    "QB": 1.0,
    "RB": 1.0,
    "WR": 1.0,
    "TE": 1.0,
    "K": 1.0,
    "DEF": 1.0,
}

COACH_TRAITS = {
    "running": {
        "id": "running",
        "style_id": 1,
        "name": "Running Coach",
        "blurb": "Ground-and-pound. Boosts all running back points.",
        "multiplier": 1.35,
        "positions": ["RB"],
    },
    "receiver": {
        "id": "receiver",
        "style_id": 2,
        "name": "Receiver Coach",
        "blurb": "Air it out. Boosts all receiver stats.",
        "multiplier": 1.15,
        "positions": ["WR", "TE"],
    },
    "qb": {
        "id": "qb",
        "style_id": 3,
        "name": "QB Coach",
        "blurb": "Quarterback whisperer. Doubles all QB points.",
        "multiplier": 2.0,
        "positions": ["QB"],
    },
}

COACH_STYLE_ID_TO_TRAIT = {v["style_id"]: k for k, v in COACH_TRAITS.items()}

ROSTER_SLOTS = [
    {"code": "QB", "label": "QB", "eligible": ["QB"]},
    {"code": "RB1", "label": "RB", "eligible": ["RB"]},
    {"code": "RB2", "label": "RB", "eligible": ["RB"]},
    {"code": "WR1", "label": "WR", "eligible": ["WR"]},
    {"code": "WR2", "label": "WR", "eligible": ["WR"]},
    {"code": "TE", "label": "TE", "eligible": ["TE"]},
    {"code": "FLEX", "label": "FLEX", "eligible": ["RB", "WR", "TE"]},
    {"code": "K", "label": "K", "eligible": ["K"]},
    {"code": "DEF", "label": "DEF", "eligible": ["DEF", "DST", "D/ST"]},
]

SLOT_MAP = {s["code"]: s for s in ROSTER_SLOTS}


class UserAccount(db.Model):
    __tablename__ = "user_accounts"

    id = db.Column(db.Uuid(as_uuid=True), primary_key=True)
    player_id = db.Column(db.String(16), unique=True, nullable=False, index=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=True)
    settings = db.Column(JSONType, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def to_dict(self):
        return {
            "id": str(self.id),
            "player_id": self.player_id,
            "username": self.username,
            "settings": self.settings or {},
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class League(db.Model):
    __tablename__ = "leagues"

    id = db.Column(db.String(32), primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    admin_user_id = db.Column(db.Uuid(as_uuid=True), nullable=False, index=True)
    current_week = db.Column(db.Integer, nullable=False, default=1)
    season = db.Column(db.Integer, nullable=False, default=2026)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    multipliers = db.Column(JSONType, nullable=False, default=lambda: dict(DEFAULT_MULTIPLIERS))
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    members = db.relationship("LeagueMember", backref="league", cascade="all, delete-orphan")
    teams = db.relationship("Team", backref="league", cascade="all, delete-orphan")
    matchups = db.relationship("Matchup", backref="league", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "admin_user_id": str(self.admin_user_id),
            "current_week": self.current_week,
            "season": self.season,
            "is_active": self.is_active,
            "multipliers": {**DEFAULT_MULTIPLIERS, **(self.multipliers or {})},
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class LeagueMember(db.Model):
    __tablename__ = "league_members"

    id = db.Column(db.Integer, primary_key=True)
    league_id = db.Column(db.String(32), db.ForeignKey("leagues.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Uuid(as_uuid=True), nullable=True, index=True)
    player_code = db.Column(db.String(16), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="PENDING")  # PENDING | ACCEPTED
    team_id = db.Column(db.String(32), db.ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    accepted_at = db.Column(db.DateTime(timezone=True), nullable=True)

    team = db.relationship("Team", foreign_keys=[team_id])

    __table_args__ = (
        db.UniqueConstraint("league_id", "player_code", name="unique_league_member_code"),
    )

    def to_dict(self):
        account = None
        if self.user_id:
            account = UserAccount.query.filter_by(id=self.user_id).first()
        if not account:
            account = UserAccount.query.filter_by(player_id=self.player_code).first()
        return {
            "id": self.id,
            "league_id": self.league_id,
            "user_id": str(self.user_id) if self.user_id else None,
            "player_id": self.player_code,
            "username": account.username if account else None,
            "status": self.status,
            "team_id": self.team_id,
            "team_name": self.team.name if self.team else None,
            "coach": self.team.coach_info() if self.team else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "accepted_at": self.accepted_at.isoformat() if self.accepted_at else None,
        }


class LeagueState(db.Model):
    __tablename__ = "league_state"

    id = db.Column(db.Integer, primary_key=True)
    current_week = db.Column(db.Integer, nullable=False, default=8)
    season = db.Column(db.Integer, nullable=False, default=2026)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def to_dict(self):
        return {
            "current_week": self.current_week,
            "season": self.season,
            "is_active": self.is_active,
        }


class Team(db.Model):
    __tablename__ = "teams"

    id = db.Column(db.String(32), primary_key=True)
    league_id = db.Column(db.String(32), db.ForeignKey("leagues.id", ondelete="CASCADE"), nullable=True, index=True)
    user_id = db.Column(db.Uuid(as_uuid=True), nullable=True)  # Plain UUID for Increment 2/3
    name = db.Column(db.String(100), nullable=False)
    coach_style_id = db.Column(db.Integer, nullable=False, default=0)
    coach_trait = db.Column(db.String(32), nullable=True)
    upgrade_points = db.Column(db.Integer, nullable=False, default=100)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    # Relationships
    stadium = db.relationship("Stadium", backref="team", uselist=False, cascade="all, delete-orphan")
    performances = db.relationship("WeeklyPerformance", backref="team", cascade="all, delete-orphan")
    roster_slots = db.relationship("RosterSlot", backref="team", cascade="all, delete-orphan")

    def resolved_coach_trait(self) -> str | None:
        if self.coach_trait and self.coach_trait in COACH_TRAITS:
            return self.coach_trait
        return COACH_STYLE_ID_TO_TRAIT.get(self.coach_style_id)

    def coach_info(self):
        trait_key = self.resolved_coach_trait()
        return COACH_TRAITS.get(trait_key) if trait_key else None

    def to_dict(self):
        return {
            "id": self.id,
            "league_id": self.league_id,
            "user_id": str(self.user_id) if self.user_id else None,
            "name": self.name,
            "coach_style_id": self.coach_style_id,
            "coach_trait": self.resolved_coach_trait(),
            "coach": self.coach_info(),
            "upgrade_points": self.upgrade_points,
        }


class RosterSlot(db.Model):
    __tablename__ = "roster_slots"

    id = db.Column(db.Integer, primary_key=True)
    league_id = db.Column(db.String(32), db.ForeignKey("leagues.id", ondelete="CASCADE"), nullable=False, index=True)
    team_id = db.Column(db.String(32), db.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True)
    slot_code = db.Column(db.String(16), nullable=False)
    player_id = db.Column(db.String(32), db.ForeignKey("players.id", ondelete="CASCADE"), nullable=False)

    player = db.relationship("Player", foreign_keys=[player_id])

    __table_args__ = (
        db.UniqueConstraint("team_id", "slot_code", name="unique_team_roster_slot"),
        db.UniqueConstraint("league_id", "player_id", name="unique_league_rostered_player"),
    )

    def to_dict(self):
        return {
            "id": self.id,
            "league_id": self.league_id,
            "team_id": self.team_id,
            "slot_code": self.slot_code,
            "player_id": self.player_id,
            "player": self.player.to_dict() if self.player else None,
        }


class Stadium(db.Model):
    __tablename__ = "stadiums"

    team_id = db.Column(db.String(32), db.ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True)
    stadium_name = db.Column(db.String(100), nullable=False)
    stadium_quality = db.Column(db.Integer, nullable=False, default=50)
    player_attrition = db.Column(db.Float, nullable=False, default=0.20)
    stadium_trivia_progress = db.Column(db.Integer, nullable=False, default=0)
    attrition_trivia_progress = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def to_dict(self):
        st_prog = min(2, max(0, self.stadium_trivia_progress or 0))
        at_prog = min(2, max(0, self.attrition_trivia_progress or 0))
        return {
            "team_id": self.team_id,
            "stadium_name": self.stadium_name,
            "stadium_quality": self.stadium_quality,
            "player_attrition": self.player_attrition,
            "stadium_trivia_progress": st_prog,
            "stadium_trivia_required": 2,
            "stadium_bonus_active": st_prog >= 2,
            "attrition_trivia_progress": at_prog,
            "attrition_trivia_required": 2,
            "attrition_shield_active": at_prog >= 2,
        }


class Player(db.Model):
    __tablename__ = "players"

    id = db.Column(db.String(32), primary_key=True)  # Tank01 ID (e.g., 'p_15')
    name = db.Column(db.String(100), nullable=False)
    position = db.Column(db.String(10), nullable=False)
    nfl_team = db.Column(db.String(10), nullable=True)
    college = db.Column(db.String(100), nullable=True)

    performances = db.relationship("WeeklyPerformance", backref="player", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "position": self.position,
            "nfl_team": self.nfl_team,
            "college": self.college,
        }


class Matchup(db.Model):
    __tablename__ = "matchups"

    id = db.Column(db.String(32), primary_key=True)
    league_id = db.Column(db.String(32), db.ForeignKey("leagues.id", ondelete="CASCADE"), nullable=True, index=True)
    week = db.Column(db.Integer, nullable=False)
    season = db.Column(db.Integer, nullable=False, default=2026)
    home_team_id = db.Column(db.String(32), db.ForeignKey("teams.id", ondelete="CASCADE"))
    away_team_id = db.Column(db.String(32), db.ForeignKey("teams.id", ondelete="CASCADE"))
    status = db.Column(db.String(20), nullable=False, default="SCHEDULED")
    home_total_score = db.Column(db.Float, default=0.0)
    away_total_score = db.Column(db.Float, default=0.0)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    # Explicit relationships for home and away
    home_team = db.relationship("Team", foreign_keys=[home_team_id])
    away_team = db.relationship("Team", foreign_keys=[away_team_id])
    performances = db.relationship("WeeklyPerformance", backref="matchup", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id": self.id,
            "league_id": self.league_id,
            "week": self.week,
            "season": self.season,
            "home_team_id": self.home_team_id,
            "home_team_name": self.home_team.name if self.home_team else None,
            "away_team_id": self.away_team_id,
            "away_team_name": self.away_team.name if self.away_team else None,
            "status": self.status,
            "home_total_score": self.home_total_score,
            "away_total_score": self.away_total_score,
        }


class WeeklyPerformance(db.Model):
    __tablename__ = "weekly_performances"

    id = db.Column(db.Integer, primary_key=True)
    team_id = db.Column(db.String(32), db.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    matchup_id = db.Column(db.String(32), db.ForeignKey("matchups.id", ondelete="CASCADE"), nullable=False)
    player_id = db.Column(db.String(32), db.ForeignKey("players.id", ondelete="CASCADE"), nullable=False)
    week = db.Column(db.Integer, nullable=False)
    slot_code = db.Column(db.String(16), nullable=True)
    starter = db.Column(db.Boolean, nullable=False, default=True)
    base_score = db.Column(db.Float, nullable=False, default=0.0)
    multiplier = db.Column(db.Float, nullable=False, default=1.0)
    final_score = db.Column(db.Float, nullable=False, default=0.0)
    score_breakdown = db.Column(JSONType, nullable=True)
    status = db.Column(db.String(20), nullable=False, default="FINAL")

    def to_dict(self):
        return {
            "id": self.id,
            "player_id": self.player_id,
            "player_name": self.player.name if self.player else None,
            "position": self.player.position if self.player else None,
            "nfl_team": self.player.nfl_team if self.player else None,
            "college": self.player.college if self.player else None,
            "slot_code": self.slot_code,
            "starter": self.starter,
            "base_score": self.base_score,
            "multiplier": self.multiplier,
            "final_score": self.final_score,
            "score_breakdown": self.score_breakdown,
        }


class TriviaQuestion(db.Model):
    __tablename__ = "trivia_questions"

    id = db.Column(db.Integer, primary_key=True)
    active_date = db.Column(db.Date, unique=True, nullable=False, default=lambda: datetime.now(timezone.utc).date())
    question = db.Column(db.Text, nullable=False)
    options = db.Column(JSONType, nullable=False)
    correct_option_index = db.Column(db.Integer, nullable=False)
    points_reward = db.Column(db.Integer, nullable=False, default=25)


class TriviaLog(db.Model):
    __tablename__ = "trivia_logs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Uuid(as_uuid=True), nullable=True)
    question_id = db.Column(db.Integer, db.ForeignKey("trivia_questions.id", ondelete="CASCADE"), nullable=False)
    selected_option_index = db.Column(db.Integer, nullable=True)
    is_correct = db.Column(db.Boolean, nullable=False)
    answered_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        db.UniqueConstraint("user_id", "question_id", name="unique_daily_attempt"),
    )


class ApiCache(db.Model):
    """TTL-based cache in Supabase PostgreSQL for Tank01 RapidAPI responses."""
    __tablename__ = "api_cache"

    id = db.Column(db.Integer, primary_key=True)
    cache_key = db.Column(db.String(255), unique=True, nullable=False, index=True)
    endpoint = db.Column(db.String(120), nullable=False)
    params = db.Column(JSONType, nullable=True)
    payload = db.Column(JSONType, nullable=False)
    fetched_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)

    def is_expired(self) -> bool:
        now = datetime.now(timezone.utc)
        exp = self.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        return now >= exp

    def to_dict(self):
        return {
            "cache_key": self.cache_key,
            "endpoint": self.endpoint,
            "params": self.params,
            "fetched_at": self.fetched_at.isoformat() if self.fetched_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "is_expired": self.is_expired(),
        }


class PlayerWeeklyStats(db.Model):
    """Normalized weekly NFL player stats & fantasy points synced from Tank01."""
    __tablename__ = "player_weekly_stats"

    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.String(32), db.ForeignKey("players.id", ondelete="CASCADE"), nullable=False, index=True)
    season = db.Column(db.Integer, nullable=False, default=2026)
    week = db.Column(db.Integer, nullable=False, index=True)
    game_id = db.Column(db.String(64), nullable=True)
    fantasy_points = db.Column(db.Float, nullable=False, default=0.0)
    raw_stats = db.Column(JSONType, nullable=True)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        db.UniqueConstraint("player_id", "season", "week", name="unique_player_season_week"),
    )

    def to_dict(self):
        return {
            "player_id": self.player_id,
            "season": self.season,
            "week": self.week,
            "game_id": self.game_id,
            "fantasy_points": self.fantasy_points,
            "raw_stats": self.raw_stats,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class ApiMonthlyUsage(db.Model):
    """Tracks outbound Tank01 RapidAPI requests per UTC month to enforce a hard safety cap."""
    __tablename__ = "api_monthly_usage"

    month_key = db.Column(db.String(7), primary_key=True)  # UTC 'YYYY-MM'
    request_count = db.Column(db.Integer, nullable=False, default=0)
    monthly_limit = db.Column(db.Integer, nullable=False, default=900)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def to_dict(self):
        used = int(self.request_count or 0)
        limit = int(self.monthly_limit or 900)
        return {
            "month_key": self.month_key,
            "requests_used": used,
            "monthly_limit": limit,
            "remaining": max(0, limit - used),
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class ActiveNflGame(db.Model):
    """
    Holds ONLY the currently active week's NFL games (`nfl_games` table).
    Cleared and replaced each time the season advances to the next week, while
    `player_weekly_stats`, `matchups`, and `weekly_performances` preserve all season scores.
    """
    __tablename__ = "nfl_games"

    game_id = db.Column(db.String(64), primary_key=True)
    season = db.Column(db.Integer, nullable=False)
    week = db.Column(db.Integer, nullable=False)
    home_team = db.Column(db.String(16), nullable=True)
    away_team = db.Column(db.String(16), nullable=True)
    game_status = db.Column(db.String(32), nullable=True)
    game_date = db.Column(db.String(32), nullable=True)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def to_dict(self):
        return {
            "game_id": self.game_id,
            "season": self.season,
            "week": self.week,
            "home_team": self.home_team,
            "away_team": self.away_team,
            "game_status": self.game_status,
            "game_date": self.game_date,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
