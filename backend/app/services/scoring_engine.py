# backend/app/services/scoring_engine.py
from __future__ import annotations

import hashlib
import random
from datetime import datetime, timezone
from typing import Any

from app.extensions import db
from app.models import (
    COACH_TRAITS,
    DEFAULT_MULTIPLIERS,
    ROSTER_SLOTS,
    League,
    Matchup,
    Player,
    PlayerWeeklyStats,
    RosterSlot,
    Stadium,
    Team,
    TriviaQuestion,
    WeeklyPerformance,
)

STADIUM_BONUS_MULT = 1.05   # +5% bonus when 2/2 trivia questions earned for Stadium
ATTRITION_PENALTY_MULT = 0.95  # -5% point loss unless 2/2 trivia questions earned for Attrition Shield

DEMO_PLAYERS = [
    # QBs
    ("p_qb_1", "Josh Allen", "QB", "BUF", "Wyoming"),
    ("p_qb_2", "Jalen Hurts", "QB", "PHI", "Oklahoma"),
    ("p_qb_3", "Lamar Jackson", "QB", "BAL", "Louisville"),
    ("p_qb_4", "Patrick Mahomes", "QB", "KC", "Texas Tech"),
    ("p_qb_5", "Joe Burrow", "QB", "CIN", "LSU"),
    ("p_qb_6", "Jayden Daniels", "QB", "WAS", "LSU"),
    ("p_qb_7", "C.J. Stroud", "QB", "HOU", "Ohio State"),
    ("p_qb_8", "Jared Goff", "QB", "DET", "California"),
    # RBs
    ("p_rb_1", "Saquon Barkley", "RB", "PHI", "Penn State"),
    ("p_rb_2", "Bijan Robinson", "RB", "ATL", "Texas"),
    ("p_rb_3", "Derrick Henry", "RB", "BAL", "Alabama"),
    ("p_rb_4", "Jahmyr Gibbs", "RB", "DET", "Alabama"),
    ("p_rb_5", "Christian McCaffrey", "RB", "SF", "Stanford"),
    ("p_rb_6", "Breece Hall", "RB", "NYJ", "Iowa State"),
    ("p_rb_7", "Jonathan Taylor", "RB", "IND", "Wisconsin"),
    ("p_rb_8", "Kyren Williams", "RB", "LAR", "Notre Dame"),
    ("p_rb_9", "De'Von Achane", "RB", "MIA", "Texas A&M"),
    ("p_rb_10", "Josh Jacobs", "RB", "GB", "Alabama"),
    # WRs
    ("p_wr_1", "Ja'Marr Chase", "WR", "CIN", "LSU"),
    ("p_wr_2", "Justin Jefferson", "WR", "MIN", "LSU"),
    ("p_wr_3", "CeeDee Lamb", "WR", "DAL", "Oklahoma"),
    ("p_wr_4", "Amon-Ra St. Brown", "WR", "DET", "USC"),
    ("p_wr_5", "Puka Nacua", "WR", "LAR", "BYU"),
    ("p_wr_6", "Malik Nabers", "WR", "NYG", "LSU"),
    ("p_wr_7", "A.J. Brown", "WR", "PHI", "Ole Miss"),
    ("p_wr_8", "Nico Collins", "WR", "HOU", "Michigan"),
    ("p_wr_9", "Tyreek Hill", "WR", "MIA", "West Alabama"),
    ("p_wr_10", "Garrett Wilson", "WR", "NYJ", "Ohio State"),
    ("p_wr_11", "Drake London", "WR", "ATL", "USC"),
    ("p_wr_12", "Brian Thomas Jr.", "WR", "JAX", "LSU"),
    # TEs
    ("p_te_1", "Brock Bowers", "TE", "LV", "Georgia"),
    ("p_te_2", "Trey McBride", "TE", "ARI", "Colorado State"),
    ("p_te_3", "George Kittle", "TE", "SF", "Iowa"),
    ("p_te_4", "Sam LaPorta", "TE", "DET", "Iowa"),
    ("p_te_5", "Travis Kelce", "TE", "KC", "Cincinnati"),
    ("p_te_6", "Mark Andrews", "TE", "BAL", "Oklahoma"),
    # Ks
    ("p_k_1", "Brandon Aubrey", "K", "DAL", "Notre Dame"),
    ("p_k_2", "Harrison Butker", "K", "KC", "Georgia Tech"),
    ("p_k_3", "Justin Tucker", "K", "BAL", "Texas"),
    ("p_k_4", "Ka'imi Fairbairn", "K", "HOU", "UCLA"),
    ("p_k_5", "Chris Boswell", "K", "PIT", "Rice"),
    ("p_k_6", "Jake Bates", "K", "DET", "Arkansas"),
    # DEFs
    ("p_def_1", "Eagles D/ST", "DEF", "PHI", "NFL Defense"),
    ("p_def_2", "Ravens D/ST", "DEF", "BAL", "NFL Defense"),
    ("p_def_3", "Steelers D/ST", "DEF", "PIT", "NFL Defense"),
    ("p_def_4", "Broncos D/ST", "DEF", "DEN", "NFL Defense"),
    ("p_def_5", "Vikings D/ST", "DEF", "MIN", "NFL Defense"),
    ("p_def_6", "Chiefs D/ST", "DEF", "KC", "NFL Defense"),
]

DEFAULT_TRIVIA_POOL = [
    {
        "question": "Which NFL quarterback holds the single-season record for passing touchdowns (55)?",
        "options": ["Tom Brady", "Peyton Manning", "Patrick Mahomes", "Aaron Rodgers"],
        "correct_option_index": 1,
        "points_reward": 25,
    },
    {
        "question": "Which running back set the NFL single-season rushing yards record with 2,105 yards?",
        "options": ["Adrian Peterson", "Barry Sanders", "Eric Dickerson", "Saquon Barkley"],
        "correct_option_index": 2,
        "points_reward": 25,
    },
    {
        "question": "Which team has won the most Super Bowl championships in NFL history (tied at 6)?",
        "options": ["Pittsburgh Steelers & New England Patriots", "Dallas Cowboys & San Francisco 49ers", "Green Bay Packers & Kansas City Chiefs", "New York Giants & Denver Broncos"],
        "correct_option_index": 0,
        "points_reward": 25,
    },
    {
        "question": "Who is the NFL's all-time leader in career receiving yards?",
        "options": ["Larry Fitzgerald", "Randy Moss", "Terrell Owens", "Jerry Rice"],
        "correct_option_index": 3,
        "points_reward": 25,
    },
]


def _normalize_player_pos(pos: str | None) -> str:
    clean = (pos or "").strip().upper()
    if clean == "PK":
        return "K"
    if clean in ("DST", "D/ST", "DEF"):
        return "DEF"
    return clean


def _player_dedup_key(player: Player) -> tuple[str, str]:
    return ((player.name or "").strip().lower(), _normalize_player_pos(player.position))


def ensure_demo_players_seeded() -> int:
    """Seeds a baseline NFL player pool if fewer than 15 players exist, skipping existing names+positions."""
    existing_players = Player.query.all()
    if len(existing_players) >= 15:
        return 0
    existing_ids = {p.id for p in existing_players}
    existing_keys = {_player_dedup_key(p) for p in existing_players}
    added = 0
    for pid, name, pos, nfl_team, college in DEMO_PLAYERS:
        key = (name.strip().lower(), _normalize_player_pos(pos))
        if pid not in existing_ids and key not in existing_keys:
            db.session.add(Player(id=pid, name=name, position=pos, nfl_team=nfl_team, college=college))
            existing_ids.add(pid)
            existing_keys.add(key)
            added += 1
    if added:
        db.session.commit()
    return added


def deduplicate_players_in_db() -> dict[str, int]:
    """
    Merges duplicate Player rows sharing the same (name, normalized position) into a
    single canonical row (preferring real Tank01 numeric IDs or def_ IDs), preserving
    all RosterSlot, WeeklyPerformance, and PlayerWeeklyStats references.
    """
    all_players = Player.query.all()
    if not all_players:
        return {"merged_groups": 0, "deleted_duplicates": 0}

    groups: dict[tuple[str, str], list[Player]] = {}
    for p in all_players:
        groups.setdefault(_player_dedup_key(p), []).append(p)

    dup_groups = [grp for grp in groups.values() if len(grp) > 1]
    if not dup_groups:
        return {"merged_groups": 0, "deleted_duplicates": 0}

    rostered_counts: dict[str, int] = {}
    for (pid,) in db.session.query(RosterSlot.player_id).all():
        rostered_counts[pid] = rostered_counts.get(pid, 0) + 1

    stat_counts: dict[str, int] = {}
    for (pid,) in db.session.query(PlayerWeeklyStats.player_id).all():
        stat_counts[pid] = stat_counts.get(pid, 0) + 1

    def rank_key(p: Player):
        is_canonical_id = p.id.isdigit() or p.id.startswith("def_")
        return (
            0 if is_canonical_id else 1,
            0 if rostered_counts.get(p.id, 0) > 0 else 1,
            0 if stat_counts.get(p.id, 0) > 0 else 1,
            0 if (p.college and p.nfl_team) else 1,
            p.id,
        )

    deleted_duplicates = 0
    for grp in dup_groups:
        grp.sort(key=rank_key)
        canonical = grp[0]
        canonical.position = _normalize_player_pos(canonical.position) or canonical.position

        for dup in grp[1:]:
            if not canonical.nfl_team and dup.nfl_team:
                canonical.nfl_team = dup.nfl_team
            if not canonical.college and dup.college:
                canonical.college = dup.college

            # Reassign RosterSlot references
            for rs in RosterSlot.query.filter_by(player_id=dup.id).all():
                already_rostered = RosterSlot.query.filter_by(
                    league_id=rs.league_id, player_id=canonical.id
                ).first()
                if already_rostered:
                    db.session.delete(rs)
                else:
                    rs.player_id = canonical.id

            # Reassign WeeklyPerformance references
            WeeklyPerformance.query.filter_by(player_id=dup.id).update(
                {"player_id": canonical.id}, synchronize_session=False
            )

            # Reassign PlayerWeeklyStats references
            for st in PlayerWeeklyStats.query.filter_by(player_id=dup.id).all():
                clash = PlayerWeeklyStats.query.filter_by(
                    player_id=canonical.id, season=st.season, week=st.week
                ).first()
                if clash:
                    db.session.delete(st)
                else:
                    st.player_id = canonical.id

            db.session.flush()
            db.session.delete(dup)
            deleted_duplicates += 1

    db.session.commit()
    return {"merged_groups": len(dup_groups), "deleted_duplicates": deleted_duplicates}


def ensure_trivia_seeded() -> TriviaQuestion:
    """Ensures a trivia question exists for today's UTC date."""
    today = datetime.now(timezone.utc).date()
    question = TriviaQuestion.query.filter_by(active_date=today).first()
    if question:
        return question

    pick = DEFAULT_TRIVIA_POOL[today.toordinal() % len(DEFAULT_TRIVIA_POOL)]
    question = TriviaQuestion(
        active_date=today,
        question=pick["question"],
        options=pick["options"],
        correct_option_index=pick["correct_option_index"],
        points_reward=pick["points_reward"],
    )
    db.session.add(question)
    db.session.commit()
    return question


def _deterministic_rng(seed_str: str) -> random.Random:
    digest = hashlib.sha256(seed_str.encode("utf-8")).hexdigest()
    return random.Random(int(digest[:16], 16))


def _num(d: dict[str, Any], *keys: str) -> float:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            try:
                return float(d[k])
            except (TypeError, ValueError):
                pass
    return 0.0


def _pts_allowed_bracket(pts_allowed: float) -> float:
    if pts_allowed <= 0:
        return 10.0
    if pts_allowed <= 6:
        return 7.0
    if pts_allowed <= 13:
        return 4.0
    if pts_allowed <= 20:
        return 1.0
    if pts_allowed <= 27:
        return 0.0
    if pts_allowed <= 34:
        return -1.0
    return -4.0


def calculate_stats_from_raw(
    raw_stats: dict[str, Any],
    position: str | None = None,
) -> tuple[list[dict[str, Any]], float]:
    """Computes itemized fantasy point lines and base score strictly from raw Tank01 NFL stats."""
    pos_upper = (position or "").upper()
    is_def = pos_upper in ("DEF", "DST", "D/ST") or (
        any(k in raw_stats for k in ("ptsAllowed", "pointsAllowed", "sacks", "defTD", "defensiveTouchdowns"))
        and not any(isinstance(raw_stats.get(k), dict) for k in ("Passing", "Rushing", "Receiving"))
    )

    lines: list[dict[str, Any]] = []

    def add_line(label: str, value: float, rate: float, unit: str = ""):
        if value == 0:
            return
        pts = round(value * rate, 2)
        display_val = int(value) if float(value).is_integer() else round(value, 1)
        lines.append({
            "label": label,
            "value": display_val,
            "unit": unit,
            "rate": rate,
            "points": pts,
        })

    if is_def:
        defense = raw_stats.get("Defense") if isinstance(raw_stats.get("Defense"), dict) else raw_stats
        add_line("Sacks", _num(defense, "sacks"), 1.0)
        add_line(
            "Def. Interceptions",
            _num(defense, "defensiveInterceptions", "interceptions", "int"),
            2.0,
        )
        add_line("Fumbles Recovered", _num(defense, "fumblesRecovered"), 2.0)
        add_line("Defensive TDs", _num(defense, "defTD", "defensiveTouchdowns"), 6.0)
        add_line("Safeties", _num(defense, "safeties"), 2.0)
        add_line("Blocked Kicks", _num(defense, "blockedKicks"), 2.0)

        pts_allowed_raw = defense.get("ptsAllowed")
        if pts_allowed_raw is None:
            pts_allowed_raw = defense.get("pointsAllowed")
        if pts_allowed_raw not in (None, ""):
            try:
                pts_allowed = float(pts_allowed_raw)
                bracket_pts = _pts_allowed_bracket(pts_allowed)
                lines.append({
                    "label": f"Points Allowed ({int(pts_allowed)} pts)",
                    "value": 1,
                    "unit": "",
                    "rate": bracket_pts,
                    "points": bracket_pts,
                })
            except (TypeError, ValueError):
                pass

        total = round(sum(l["points"] for l in lines), 2)
        return lines, total

    passing = raw_stats.get("Passing") if isinstance(raw_stats.get("Passing"), dict) else raw_stats
    rushing = raw_stats.get("Rushing") if isinstance(raw_stats.get("Rushing"), dict) else raw_stats
    receiving = raw_stats.get("Receiving") if isinstance(raw_stats.get("Receiving"), dict) else raw_stats
    kicking = raw_stats.get("Kicking") if isinstance(raw_stats.get("Kicking"), dict) else raw_stats

    add_line("Passing Yards", _num(passing, "passYds", "passingYards"), 0.04, "yds")
    add_line("Passing TDs", _num(passing, "passTD", "passingTouchdowns"), 4.0)
    add_line("Interceptions", _num(passing, "int", "interceptions"), -2.0)
    add_line("Passing 2PT", _num(passing, "pass2Pt"), 2.0)

    add_line("Rushing Yards", _num(rushing, "rushYds", "rushingYards"), 0.1, "yds")
    add_line("Rushing TDs", _num(rushing, "rushTD", "rushingTouchdowns"), 6.0)
    add_line("Rushing 2PT", _num(rushing, "rush2Pt"), 2.0)

    add_line("Receptions", _num(receiving, "receptions", "rec"), 1.0)
    add_line("Receiving Yards", _num(receiving, "recYds", "receivingYards"), 0.1, "yds")
    add_line("Receiving TDs", _num(receiving, "recTD", "receivingTouchdowns"), 6.0)
    add_line("Receiving 2PT", _num(receiving, "rec2Pt"), 2.0)

    # Fumbles lost: check Fumbles sub-dict first, else Rushing + Receiving sub-dicts, else top-level
    fumbles_dict = raw_stats.get("Fumbles") if isinstance(raw_stats.get("Fumbles"), dict) else None
    if fumbles_dict is not None:
        fumbles_lost = _num(fumbles_dict, "fumblesLost", "fumbles")
    elif isinstance(raw_stats.get("Rushing"), dict) or isinstance(raw_stats.get("Receiving"), dict):
        rush_fum = _num(raw_stats["Rushing"], "fumblesLost") if isinstance(raw_stats.get("Rushing"), dict) else 0.0
        rec_fum = _num(raw_stats["Receiving"], "fumblesLost") if isinstance(raw_stats.get("Receiving"), dict) else 0.0
        fumbles_lost = rush_fum + rec_fum
    else:
        fumbles_lost = _num(raw_stats, "fumblesLost", "fumbles")
    add_line("Fumbles Lost", fumbles_lost, -2.0)

    add_line("Field Goals Made", _num(kicking, "fgMade"), 3.0)
    add_line("Extra Points Made", _num(kicking, "xpMade"), 1.0)

    total = round(sum(l["points"] for l in lines), 2)
    return lines, total


_extract_stats_from_raw = calculate_stats_from_raw


def _generate_synthetic_stats(player: Player, week: int, season: int) -> tuple[list[dict[str, Any]], float]:
    """Deterministic position-realistic NFL stat lines when Tank01 stats aren't synced yet."""
    rng = _deterministic_rng(f"{player.id}:{season}:{week}")
    pos = (player.position or "WR").upper()
    lines: list[dict[str, Any]] = []

    def add(label: str, value: int, rate: float, unit: str = ""):
        if value == 0:
            return
        lines.append({
            "label": label,
            "value": value,
            "unit": unit,
            "rate": rate,
            "points": round(value * rate, 2),
        })

    if pos == "QB":
        add("Passing Yards", rng.randint(185, 345), 0.04, "yds")
        add("Passing TDs", rng.choices([1, 2, 3, 4], weights=[2, 4, 3, 1])[0], 4.0)
        add("Interceptions", rng.choices([0, 1, 2], weights=[5, 4, 1])[0], -2.0)
        add("Rushing Yards", rng.randint(5, 58), 0.1, "yds")
        add("Rushing TDs", rng.choices([0, 1], weights=[7, 3])[0], 6.0)
    elif pos == "RB":
        add("Rushing Yards", rng.randint(42, 132), 0.1, "yds")
        add("Rushing TDs", rng.choices([0, 1, 2], weights=[4, 4, 2])[0], 6.0)
        recs = rng.randint(1, 6)
        add("Receptions", recs, 1.0)
        add("Receiving Yards", recs * rng.randint(5, 11), 0.1, "yds")
    elif pos in ("WR", "TE"):
        recs = rng.randint(3, 10) if pos == "WR" else rng.randint(2, 8)
        add("Receptions", recs, 1.0)
        add("Receiving Yards", recs * rng.randint(9, 17), 0.1, "yds")
        add("Receiving TDs", rng.choices([0, 1, 2], weights=[5, 4, 1])[0], 6.0)
    elif pos == "K":
        add("Field Goals Made", rng.randint(1, 4), 3.0)
        add("Extra Points Made", rng.randint(1, 5), 1.0)
    else:  # DEF / DST
        add("Sacks", rng.randint(1, 5), 1.0)
        add("Def. Interceptions", rng.choices([0, 1, 2], weights=[4, 4, 2])[0], 2.0)
        add("Points Allowed Bonus", rng.choices([0, 1, 4, 7], weights=[2, 3, 3, 2])[0], 1.0)

    total = round(sum(l["points"] for l in lines), 2)
    return lines, total


def compute_player_breakdown(
    player: Player,
    team: Team | None,
    league: League | None,
    week: int,
    season: int = 2026,
    stadium: Stadium | None = None,
    override_base: float | None = None,
) -> dict[str, Any]:
    """Calculates itemized stats, multipliers, stadium bonus, attrition shield, and final score."""
    pos = (player.position or "WR").upper()
    norm_pos = "DEF" if pos in ("DST", "D/ST", "DEF") else pos

    stat_row = PlayerWeeklyStats.query.filter_by(
        player_id=player.id, season=season, week=week
    ).first()

    stats_lines: list[dict[str, Any]] = []
    source = "synced"
    if stat_row and isinstance(stat_row.raw_stats, dict):
        stats_lines, base_score = calculate_stats_from_raw(stat_row.raw_stats, player.position)
        if not stats_lines and base_score:
            stats_lines = [{"label": "Synced Fantasy Points", "value": base_score, "unit": "pts", "rate": 1.0, "points": base_score}]
    elif override_base is not None:
        source = "recorded"
        stats_lines, synth_total = _generate_synthetic_stats(player, week, season)
        if abs(synth_total - override_base) > 0.05:
            diff = round(override_base - synth_total, 2)
            stats_lines.append({"label": "Bonus / Yardage Adjustment", "value": 1, "unit": "", "rate": diff, "points": diff})
        base_score = round(override_base, 2)
    else:
        source = "simulated"
        stats_lines, base_score = _generate_synthetic_stats(player, week, season)

    # 1. League position multiplier
    league_mults = {**DEFAULT_MULTIPLIERS, **((league.multipliers if league else None) or {})}
    league_mult = float(league_mults.get(norm_pos, 1.0))

    # 2. Coach trait multiplier
    coach = team.coach_info() if team else None
    coach_mult = 1.0
    coach_name = coach["name"] if coach else None
    if coach and norm_pos in coach["positions"]:
        coach_mult = float(coach["multiplier"])

    # 3. Stadium bonus (2/2 trivia questions) & Player attrition shield (2/2 trivia questions)
    if stadium is None and team is not None:
        stadium = team.stadium or Stadium.query.filter_by(team_id=team.id).first()

    stadium_bonus_active = bool(stadium and (stadium.stadium_trivia_progress or 0) >= 2)
    attrition_shield_active = bool(stadium and (stadium.attrition_trivia_progress or 0) >= 2)

    stadium_mult = STADIUM_BONUS_MULT if stadium_bonus_active else 1.0
    attrition_mult = 1.0 if attrition_shield_active else ATTRITION_PENALTY_MULT

    total_mult = round(league_mult * coach_mult * stadium_mult * attrition_mult, 4)
    final_score = round(base_score * total_mult, 2)

    breakdown = {
        "source": source,
        "stats": stats_lines,
        "base_score": base_score,
        "league_multiplier": league_mult,
        "coach_name": coach_name,
        "coach_multiplier": coach_mult,
        "coach_applied": coach_mult != 1.0,
        "stadium_bonus_active": stadium_bonus_active,
        "stadium_multiplier": stadium_mult,
        "attrition_shield_active": attrition_shield_active,
        "attrition_multiplier": attrition_mult,
        "total_multiplier": total_mult,
        "final_score": final_score,
    }
    return {
        "base_score": base_score,
        "multiplier": total_mult,
        "final_score": final_score,
        "score_breakdown": breakdown,
    }


def generate_league_schedule(
    league: League,
    num_weeks: int = 14,
    replace_future_only: bool = True,
) -> list[Matchup]:
    """
    Generates a randomized round-robin schedule for all teams in a league.
    Preserves finalized / past matchups when replace_future_only=True.
    """
    teams = Team.query.filter_by(league_id=league.id).all()
    if len(teams) < 2:
        return []

    start_week = league.current_week if replace_future_only else 1

    # Remove only unfinalized matchups from start_week onward
    query = Matchup.query.filter(
        Matchup.league_id == league.id,
        Matchup.week >= start_week,
    )
    if replace_future_only:
        query = query.filter(Matchup.status != "FINAL")
    for old in query.all():
        db.session.delete(old)
    db.session.flush()

    team_ids = [t.id for t in teams]
    random.shuffle(team_ids)

    # Standard circle method for round-robin
    if len(team_ids) % 2 == 1:
        team_ids.append(None)  # BYE week

    n = len(team_ids)
    half = n // 2
    rounds: list[list[tuple[str, str]]] = []

    rotating = list(team_ids)
    for r in range(n - 1):
        pairs: list[tuple[str, str]] = []
        for i in range(half):
            t1 = rotating[i]
            t2 = rotating[n - 1 - i]
            if t1 is not None and t2 is not None:
                if (r + i) % 2 == 0:
                    pairs.append((t1, t2))
                else:
                    pairs.append((t2, t1))
        rounds.append(pairs)
        rotating = [rotating[0]] + [rotating[-1]] + rotating[1:-1]

    created: list[Matchup] = []
    for week in range(start_week, num_weeks + 1):
        round_pairs = rounds[(week - 1) % len(rounds)]
        for idx, (home_id, away_id) in enumerate(round_pairs, start=1):
            mid = f"m_{league.id}_w{week}_{idx}"[:32]
            existing = Matchup.query.filter_by(id=mid).first()
            if existing:
                continue
            m = Matchup(
                id=mid,
                league_id=league.id,
                week=week,
                season=league.season,
                home_team_id=home_id,
                away_team_id=away_id,
                status="SCHEDULED" if week > league.current_week else "IN_PROGRESS",
                home_total_score=0.0,
                away_total_score=0.0,
            )
            db.session.add(m)
            created.append(m)

    db.session.commit()
    return created


def score_matchup(matchup: Matchup, league: League | None = None, finalize: bool = False) -> Matchup:
    """Computes/refreshes WeeklyPerformance rows and team totals for a matchup."""
    if league is None and matchup.league_id:
        league = League.query.filter_by(id=matchup.league_id).first()

    # Clear existing unfinalized performances for this matchup before recalculating
    WeeklyPerformance.query.filter_by(matchup_id=matchup.id).delete()
    db.session.flush()

    slot_order = {s["code"]: idx for idx, s in enumerate(ROSTER_SLOTS)}

    def score_side(team: Team | None) -> float:
        if not team:
            return 0.0
        slots = (
            RosterSlot.query.filter_by(team_id=team.id)
            .all()
        )
        slots.sort(key=lambda s: slot_order.get(s.slot_code, 99))
        stadium = Stadium.query.filter_by(team_id=team.id).first()
        total = 0.0
        for rs in slots:
            if not rs.player:
                continue
            calc = compute_player_breakdown(
                player=rs.player,
                team=team,
                league=league,
                week=matchup.week,
                season=matchup.season,
                stadium=stadium,
            )
            perf = WeeklyPerformance(
                team_id=team.id,
                matchup_id=matchup.id,
                player_id=rs.player_id,
                week=matchup.week,
                slot_code=rs.slot_code,
                starter=True,
                base_score=calc["base_score"],
                multiplier=calc["multiplier"],
                final_score=calc["final_score"],
                score_breakdown=calc["score_breakdown"],
                status="FINAL" if finalize else "LIVE",
            )
            db.session.add(perf)
            total += calc["final_score"]
        return round(total, 2)

    matchup.home_total_score = score_side(matchup.home_team)
    matchup.away_total_score = score_side(matchup.away_team)
    matchup.status = "FINAL" if finalize else ("IN_PROGRESS" if not league or matchup.week == league.current_week else "SCHEDULED")
    db.session.commit()
    return matchup


def score_league_week(league: League, week: int, finalize: bool = False) -> list[Matchup]:
    """Scores every matchup in a league for the given week."""
    matchups = Matchup.query.filter_by(league_id=league.id, week=week).all()
    for m in matchups:
        score_matchup(m, league=league, finalize=finalize)
    return matchups


def serialize_matchup_detail(matchup: Matchup) -> dict[str, Any]:
    """Serializes a matchup with full rosters, coach traits, and guaranteed score breakdowns."""
    league = League.query.filter_by(id=matchup.league_id).first() if matchup.league_id else None

    performances = (
        WeeklyPerformance.query
        .filter_by(matchup_id=matchup.id)
        .join(Player, WeeklyPerformance.player_id == Player.id)
        .all()
    )

    # If this is a league matchup with rostered players and no performances yet (not future scheduled), score it now
    if not performances and matchup.league_id and (not league or matchup.week <= league.current_week):
        score_matchup(matchup, league=league, finalize=(matchup.status == "FINAL"))
        performances = (
            WeeklyPerformance.query
            .filter_by(matchup_id=matchup.id)
            .join(Player, WeeklyPerformance.player_id == Player.id)
            .all()
        )

    slot_order = {s["code"]: idx for idx, s in enumerate(ROSTER_SLOTS)}
    performances.sort(key=lambda p: (slot_order.get(p.slot_code or "", 99), p.id))

    home_roster = []
    away_roster = []

    for p in performances:
        item = p.to_dict()
        # Ensure legacy rows also return a rich breakdown when clicked
        if not item.get("score_breakdown") and p.player:
            side_team = matchup.home_team if p.team_id == matchup.home_team_id else matchup.away_team
            calc = compute_player_breakdown(
                player=p.player,
                team=side_team,
                league=league,
                week=matchup.week,
                season=matchup.season,
                override_base=p.base_score,
            )
            item["score_breakdown"] = calc["score_breakdown"]
        if p.team_id == matchup.home_team_id:
            home_roster.append(item)
        else:
            away_roster.append(item)

    home_stadium = Stadium.query.filter_by(team_id=matchup.home_team_id).first() if matchup.home_team_id else None
    away_stadium = Stadium.query.filter_by(team_id=matchup.away_team_id).first() if matchup.away_team_id else None

    return {
        "matchup_id": matchup.id,
        "league_id": matchup.league_id,
        "week": matchup.week,
        "season": matchup.season,
        "status": matchup.status,
        "home_team": {
            "id": matchup.home_team.id if matchup.home_team else matchup.home_team_id,
            "name": matchup.home_team.name if matchup.home_team else "Home Team",
            "coach": matchup.home_team.coach_info() if matchup.home_team else None,
            "stadium_bonus_active": bool(home_stadium and (home_stadium.stadium_trivia_progress or 0) >= 2),
            "attrition_shield_active": bool(home_stadium and (home_stadium.attrition_trivia_progress or 0) >= 2),
            "score": matchup.home_total_score,
            "roster": home_roster,
        },
        "away_team": {
            "id": matchup.away_team.id if matchup.away_team else matchup.away_team_id,
            "name": matchup.away_team.name if matchup.away_team else "Away Team",
            "coach": matchup.away_team.coach_info() if matchup.away_team else None,
            "stadium_bonus_active": bool(away_stadium and (away_stadium.stadium_trivia_progress or 0) >= 2),
            "attrition_shield_active": bool(away_stadium and (away_stadium.attrition_trivia_progress or 0) >= 2),
            "score": matchup.away_total_score,
            "roster": away_roster,
        },
    }
