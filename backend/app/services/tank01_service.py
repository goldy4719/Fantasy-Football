# backend/app/services/tank01_service.py
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.extensions import db
from app.models import (
    ActiveNflGame,
    ApiCache,
    ApiMonthlyUsage,
    Player,
    PlayerWeeklyStats,
    RosterSlot,
    WeeklyPerformance,
)
from app.services.scoring_engine import calculate_stats_from_raw, deduplicate_players_in_db

TANK01_HOST = "tank01-nfl-live-in-game-real-time-statistics-nfl.p.rapidapi.com"
TANK01_BASE_URL = f"https://{TANK01_HOST}"

# TTLs (in seconds) to protect RapidAPI's 1,000/month quota
TTL_FINAL_PERMANENT = 60 * 60 * 24 * 365 * 10  # 10 years — finalized games never re-fetch
TTL_TEAMS = 60 * 60 * 24 * 30                  # 30 days
TTL_PLAYER_LIST = 60 * 60 * 24 * 7             # 7 days
TTL_TEAM_ROSTER = 60 * 60 * 12                 # 12 hours
TTL_WEEK_SCHEDULE = 60 * 60 * 6                # 6 hours while games are still pending
TTL_BOXSCORE_NOT_STARTED = 60 * 60             # 1 hour
TTL_BOXSCORE_LIVE = 60 * 5                     # 5 minutes while game is live
TTL_BOXSCORE_FINAL = TTL_FINAL_PERMANENT

FANTASY_POSITIONS = {"QB", "RB", "WR", "TE", "K"}

NFL_DEFENSES = [
    ("ARI", "Cardinals"), ("ATL", "Falcons"), ("BAL", "Ravens"), ("BUF", "Bills"),
    ("CAR", "Panthers"), ("CHI", "Bears"), ("CIN", "Bengals"), ("CLE", "Browns"),
    ("DAL", "Cowboys"), ("DEN", "Broncos"), ("DET", "Lions"), ("GB", "Packers"),
    ("HOU", "Texans"), ("IND", "Colts"), ("JAX", "Jaguars"), ("KC", "Chiefs"),
    ("LAC", "Chargers"), ("LAR", "Rams"), ("LV", "Raiders"), ("MIA", "Dolphins"),
    ("MIN", "Vikings"), ("NE", "Patriots"), ("NO", "Saints"), ("NYG", "Giants"),
    ("NYJ", "Jets"), ("PHI", "Eagles"), ("PIT", "Steelers"), ("SEA", "Seahawks"),
    ("SF", "49ers"), ("TB", "Buccaneers"), ("TEN", "Titans"), ("WAS", "Commanders"),
]

DEMO_PLAYER_PREFIXES = ("p_qb_", "p_rb_", "p_wr_", "p_te_", "p_k_", "p_def_")


class Tank01ConfigError(RuntimeError):
    """Raised when RAPIDAPI_KEY is missing or still set to a placeholder."""


class Tank01APIError(RuntimeError):
    """Raised when Tank01 RapidAPI returns an error response."""


class Tank01QuotaExceededError(Tank01APIError):
    """Raised when the monthly RapidAPI safety request cap has been reached."""


def _normalize_pos(pos: str | None) -> str:
    clean = (pos or "").strip().upper()
    if clean == "PK":
        return "K"
    if clean in ("DST", "D/ST"):
        return "DEF"
    return clean


def _upsert_rows(
    model,
    rows: list[dict[str, Any]],
    index_elements: list[str],
    update_cols: list[str] | None = None,
    chunk_size: int = 500,
) -> None:
    if not rows:
        return
    dialect = db.engine.dialect.name
    insert_fn = pg_insert if dialect == "postgresql" else sqlite_insert

    for i in range(0, len(rows), chunk_size):
        chunk = rows[i : i + chunk_size]
        stmt = insert_fn(model).values(chunk)
        if update_cols:
            stmt = stmt.on_conflict_do_update(
                index_elements=index_elements,
                set_={col: getattr(stmt.excluded, col) for col in update_cols},
            )
        else:
            stmt = stmt.on_conflict_do_nothing(index_elements=index_elements)
        db.session.execute(stmt)


class Tank01Service:
    """Client and Supabase PostgreSQL cache-aside service for Tank01 NFL RapidAPI."""

    def __init__(
        self,
        api_key: str | None = None,
        host: str = TANK01_HOST,
        timeout: float = 15.0,
        monthly_limit: int | None = None,
        request_delay: float = 0.25,
    ):
        self.api_key = api_key if api_key is not None else os.getenv("RAPIDAPI_KEY", "")
        self.host = host
        self.base_url = f"https://{host}"
        self.timeout = timeout
        self.request_delay = max(0.0, float(request_delay))
        if monthly_limit is not None:
            self.monthly_limit = int(monthly_limit)
        else:
            try:
                self.monthly_limit = max(1, int(os.getenv("TANK01_MONTHLY_LIMIT", "900")))
            except ValueError:
                self.monthly_limit = 900

    def _validate_api_key(self) -> None:
        if not self.api_key or "YOUR_" in self.api_key:
            raise Tank01ConfigError(
                "RAPIDAPI_KEY is not configured. Add your RapidAPI key to backend/.env."
            )

    @staticmethod
    def current_month_key() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m")

    def get_monthly_usage(self) -> dict[str, Any]:
        month_key = self.current_month_key()
        row = ApiMonthlyUsage.query.filter_by(month_key=month_key).first()
        if not row:
            return {
                "month_key": month_key,
                "requests_used": 0,
                "monthly_limit": self.monthly_limit,
                "remaining": self.monthly_limit,
                "updated_at": None,
            }
        used = int(row.request_count or 0)
        limit = self.monthly_limit
        return {
            "month_key": month_key,
            "requests_used": used,
            "monthly_limit": limit,
            "remaining": max(0, limit - used),
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }

    def _consume_monthly_quota(self) -> ApiMonthlyUsage:
        month_key = self.current_month_key()
        row = ApiMonthlyUsage.query.filter_by(month_key=month_key).first()
        if not row:
            row = ApiMonthlyUsage(
                month_key=month_key,
                request_count=0,
                monthly_limit=self.monthly_limit,
                updated_at=datetime.now(timezone.utc),
            )
            db.session.add(row)
            db.session.flush()

        row.monthly_limit = self.monthly_limit
        if (row.request_count or 0) >= self.monthly_limit:
            raise Tank01QuotaExceededError(
                f"Monthly Tank01 RapidAPI safety limit reached ({row.request_count}/{self.monthly_limit} for {month_key})."
            )

        row.request_count = (row.request_count or 0) + 1
        row.updated_at = datetime.now(timezone.utc)
        db.session.commit()
        return row

    @staticmethod
    def build_cache_key(endpoint: str, params: dict[str, Any] | None = None) -> str:
        clean_endpoint = endpoint.lstrip("/")
        if not params:
            return clean_endpoint
        normalized = {k: str(v) for k, v in sorted(params.items()) if v is not None}
        return f"{clean_endpoint}:{json.dumps(normalized, sort_keys=True, separators=(',', ':'))}"

    def _headers(self) -> dict[str, str]:
        return {
            "x-rapidapi-key": self.api_key,
            "x-rapidapi-host": self.host,
        }

    def _fetch_remote(self, endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._validate_api_key()
        self._consume_monthly_quota()

        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}

        try:
            response = httpx.get(
                url,
                headers=self._headers(),
                params=clean_params,
                timeout=self.timeout,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise Tank01APIError(f"Tank01 request failed for {endpoint}: {exc}") from exc

        data = response.json()
        if isinstance(data, dict) and data.get("error"):
            raise Tank01APIError(f"Tank01 returned error for {endpoint}: {data['error']}")
        return data

    @staticmethod
    def _is_permanent_cache(cached: ApiCache) -> bool:
        if not cached.expires_at:
            return False
        now = datetime.now(timezone.utc)
        exp = cached.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        return (exp - now) > timedelta(days=365)

    def get_or_fetch(
        self,
        endpoint: str,
        params: dict[str, Any] | None = None,
        ttl_seconds: int = TTL_WEEK_SCHEDULE,
        force_refresh: bool = False,
        dynamic_ttl_fn=None,
        cache_only: bool = False,
        allow_refetch_final: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        """
        Cache-aside lookup in Supabase PostgreSQL (`api_cache` table).
        Returns `(payload, cache_hit)`.
        When `cache_only=True`, never calls RapidAPI.
        """
        cache_key = self.build_cache_key(endpoint, params)
        cached = ApiCache.query.filter_by(cache_key=cache_key).first()

        if cache_only:
            if cached is not None:
                return cached.payload, True
            raise Tank01APIError(
                f"No cached data available in database for {endpoint} (API call skipped for past/DB-only week)."
            )

        if cached and not force_refresh and not cached.is_expired():
            return cached.payload, True

        if cached and force_refresh and not allow_refetch_final and self._is_permanent_cache(cached):
            return cached.payload, True

        try:
            payload = self._fetch_remote(endpoint, params)
        except (Tank01APIError, Tank01ConfigError):
            if cached is not None:
                return cached.payload, True
            raise

        effective_ttl = dynamic_ttl_fn(payload) if dynamic_ttl_fn else ttl_seconds
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(seconds=effective_ttl)

        if cached:
            cached.payload = payload
            cached.params = params or {}
            cached.fetched_at = now
            cached.expires_at = expires_at
        else:
            cached = ApiCache(
                cache_key=cache_key,
                endpoint=endpoint.lstrip("/"),
                params=params or {},
                payload=payload,
                fetched_at=now,
                expires_at=expires_at,
            )
            db.session.add(cached)

        db.session.commit()
        return payload, False

    # ------------------------------------------------------------------
    # Tank01 Endpoint Wrappers
    # ------------------------------------------------------------------

    def get_nfl_teams(
        self,
        rosters: bool = False,
        schedules: bool = False,
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        params = {}
        if rosters:
            params["rosters"] = "true"
        if schedules:
            params["schedules"] = "true"
        return self.get_or_fetch(
            "getNFLTeams",
            params=params,
            ttl_seconds=TTL_TEAMS,
            force_refresh=force_refresh,
            cache_only=cache_only,
        )

    def get_nfl_player_list(
        self,
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        return self.get_or_fetch(
            "getNFLPlayerList",
            params={},
            ttl_seconds=TTL_PLAYER_LIST,
            force_refresh=force_refresh,
            cache_only=cache_only,
        )

    def get_nfl_team_roster(
        self,
        team_abv: str,
        get_stats: bool = True,
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        params: dict[str, Any] = {"teamAbv": team_abv.upper()}
        if get_stats:
            params["getStats"] = "true"
        return self.get_or_fetch(
            "getNFLTeamRoster",
            params=params,
            ttl_seconds=TTL_TEAM_ROSTER,
            force_refresh=force_refresh,
            cache_only=cache_only,
        )

    def get_games_for_week(
        self,
        week: int | str,
        season: int | None = None,
        season_type: str = "reg",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        params: dict[str, Any] = {"week": str(week), "seasonType": season_type}
        if season is not None:
            params["season"] = str(season)

        def _schedule_ttl(payload: dict[str, Any]) -> int:
            games = payload.get("body")
            if isinstance(games, list) and games:
                if all(str(g.get("gameStatusCode", "")) == "2" for g in games if isinstance(g, dict)):
                    return TTL_FINAL_PERMANENT
            return TTL_WEEK_SCHEDULE

        return self.get_or_fetch(
            "getNFLGamesForWeek",
            params=params,
            ttl_seconds=TTL_WEEK_SCHEDULE,
            force_refresh=force_refresh,
            dynamic_ttl_fn=_schedule_ttl,
            cache_only=cache_only,
        )

    def get_box_score(
        self,
        game_id: str,
        fantasy_points: bool = False,
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        """Fetches raw NFL box score stats (fantasyPoints=false by default; scoring happens in our backend)."""
        params: dict[str, Any] = {
            "gameID": game_id,
            "fantasyPoints": "true" if fantasy_points else "false",
        }

        def _boxscore_ttl(payload: dict[str, Any]) -> int:
            body = payload.get("body") or {}
            status_code = str(body.get("gameStatusCode", ""))
            if status_code == "2":  # Completed / Final -> cache permanently
                return TTL_BOXSCORE_FINAL
            if status_code == "1":  # Live in progress
                return TTL_BOXSCORE_LIVE
            return TTL_BOXSCORE_NOT_STARTED

        return self.get_or_fetch(
            "getNFLBoxScore",
            params=params,
            ttl_seconds=TTL_BOXSCORE_LIVE,
            force_refresh=force_refresh,
            dynamic_ttl_fn=_boxscore_ttl,
            cache_only=cache_only,
        )

    # ------------------------------------------------------------------
    # Supabase Sync Helpers (Normalized SQL Tables)
    # ------------------------------------------------------------------

    def _cleanup_unrostered_demo_players(self) -> int:
        rostered_ids = {r[0] for r in db.session.query(RosterSlot.player_id).distinct().all()}
        perf_ids = {r[0] for r in db.session.query(WeeklyPerformance.player_id).distinct().all()}
        stat_ids = {r[0] for r in db.session.query(PlayerWeeklyStats.player_id).distinct().all()}
        keep_ids = rostered_ids | perf_ids | stat_ids

        removed = 0
        for p in Player.query.all():
            if p.id.startswith(DEMO_PLAYER_PREFIXES) and p.id not in keep_ids:
                db.session.delete(p)
                removed += 1
        return removed

    def sync_players_to_db(self, force_refresh: bool = False) -> dict[str, Any]:
        """
        Fetches Tank01 fantasy-relevant players (QB/RB/WR/TE/K), deduplicates,
        upserts them alongside all 32 NFL defenses, and prunes unused demo stubs.
        """
        payload, cache_hit = self.get_nfl_player_list(force_refresh=force_refresh)
        players_raw = payload.get("body", [])
        if not isinstance(players_raw, list):
            players_raw = []

        deduped: dict[str, dict[str, Any]] = {}
        for p in players_raw:
            if not isinstance(p, dict):
                continue
            pid = str(p.get("playerID") or "").strip()[:32]
            name = (p.get("longName") or p.get("espnName") or p.get("cbsShortName") or "").strip()[:100]
            pos = _normalize_pos(p.get("pos"))
            if not pid or not name or pos not in FANTASY_POSITIONS:
                continue
            deduped[pid] = {
                "id": pid,
                "name": name,
                "position": pos[:10],
                "nfl_team": (p.get("team") or "")[:10] or None,
                "college": (p.get("school") or p.get("college") or "")[:100] or None,
            }

        # Seed all 32 NFL Team Defenses with 0 API calls
        for abv, mascot in NFL_DEFENSES:
            def_id = f"def_{abv}"
            deduped[def_id] = {
                "id": def_id,
                "name": f"{mascot} D/ST",
                "position": "DEF",
                "nfl_team": abv,
                "college": "NFL Defense",
            }

        rows = list(deduped.values())
        _upsert_rows(
            Player,
            rows,
            index_elements=["id"],
            update_cols=["name", "position", "nfl_team", "college"],
        )
        removed_demos = self._cleanup_unrostered_demo_players() if rows else 0
        db.session.commit()
        dedup_res = deduplicate_players_in_db()

        return {
            "synced": len(rows),
            "demo_removed": removed_demos,
            "deduplicated": dedup_res["deleted_duplicates"],
            "cache_hit": cache_hit,
            "api_calls_made": 0 if cache_hit else 1,
            "monthly_usage": self.get_monthly_usage(),
        }

    def _replace_active_nfl_games(self, games: list[dict[str, Any]], season: int, week: int) -> int:
        """Deletes old week games from `nfl_games` and inserts the current week's games."""
        ActiveNflGame.query.delete()
        seen: set[str] = set()
        now_utc = datetime.now(timezone.utc)
        count = 0
        for g in games:
            if not isinstance(g, dict):
                continue
            gid = str(g.get("gameID") or "").strip()[:64]
            if not gid or gid in seen:
                continue
            seen.add(gid)
            db.session.add(ActiveNflGame(
                game_id=gid,
                season=season,
                week=week,
                home_team=(g.get("home") or g.get("homeTeam") or "")[:16] or None,
                away_team=(g.get("away") or g.get("awayTeam") or "")[:16] or None,
                game_status=(g.get("gameStatus") or g.get("gameStatusCode") or "")[:32] or None,
                game_date=(g.get("gameDate") or "")[:32] or None,
                updated_at=now_utc,
            ))
            count += 1
        return count

    def sync_week_stats_to_db(
        self,
        week: int,
        season: int = 2026,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """
        Fetches raw box score stats for a week (0 calls if already synced unless force_refresh=True),
        replaces `nfl_games` with the new week's active games, computes fantasy points strictly in
        our backend from raw stats (including body.DST defenses), and preserves all weeks in
        `player_weekly_stats`.
        """
        if not force_refresh:
            existing_week = PlayerWeeklyStats.query.filter_by(season=season, week=week).first()
            if existing_week is not None:
                active_games_count = 0
                try:
                    cached_games, _ = self.get_games_for_week(week=week, season=season, cache_only=True)
                    games_list = cached_games.get("body", [])
                    if isinstance(games_list, list):
                        active_games_count = self._replace_active_nfl_games(games_list, season, week)
                        db.session.commit()
                except Tank01APIError:
                    pass
                return {
                    "season": season,
                    "week": week,
                    "games_processed": 0,
                    "active_games_count": active_games_count,
                    "players_synced": 0,
                    "api_calls_made": 0,
                    "games_cache_hit": True,
                    "boxscore_cache_hits": 0,
                    "skipped_already_synced": True,
                    "errors": [],
                    "monthly_usage": self.get_monthly_usage(),
                }

        games_payload, games_cache_hit = self.get_games_for_week(
            week=week, season=season, force_refresh=force_refresh
        )
        api_calls_made = 0 if games_cache_hit else 1

        games = games_payload.get("body", [])
        if not isinstance(games, list):
            ActiveNflGame.query.delete()
            db.session.commit()
            return {
                "season": season,
                "week": week,
                "games_processed": 0,
                "active_games_count": 0,
                "players_synced": 0,
                "api_calls_made": api_calls_made,
                "games_cache_hit": games_cache_hit,
                "boxscore_cache_hits": 0,
                "skipped_already_synced": False,
                "errors": [],
                "monthly_usage": self.get_monthly_usage(),
            }

        active_games_count = self._replace_active_nfl_games(games, season, week)

        stat_rows_by_key: dict[tuple[str, int, int], dict[str, Any]] = {}
        player_stubs: dict[str, dict[str, Any]] = {}
        boxscore_cache_hits = 0
        games_processed = 0
        errors: list[str] = []

        for game in games:
            if not isinstance(game, dict):
                continue
            game_id = game.get("gameID")
            if not game_id:
                continue

            try:
                box_payload, box_hit = self.get_box_score(
                    game_id=game_id,
                    fantasy_points=False,
                    force_refresh=force_refresh,
                )
            except Tank01QuotaExceededError as exc:
                errors.append(str(exc))
                break
            except Tank01APIError as exc:
                errors.append(f"{game_id}: {exc}")
                continue

            games_processed += 1
            if box_hit:
                boxscore_cache_hits += 1
            else:
                api_calls_made += 1
                if self.request_delay > 0:
                    time.sleep(self.request_delay)

            body = box_payload.get("body") or {}
            now_utc = datetime.now(timezone.utc)

            # 1. Offensive & kicking players
            player_stats_map = body.get("playerStats") or {}
            if isinstance(player_stats_map, dict):
                for pid, stats in player_stats_map.items():
                    if not isinstance(stats, dict):
                        continue
                    clean_pid = str(pid).strip()[:32]
                    if not clean_pid:
                        continue
                    name = (stats.get("longName") or stats.get("playerName") or f"Player {clean_pid}")[:100]
                    pos = (_normalize_pos(stats.get("pos")) or "UNK")[:10]
                    team_abv = (stats.get("teamAbv") or stats.get("team") or "")[:10] or None

                    player_stubs[clean_pid] = {
                        "id": clean_pid,
                        "name": name,
                        "position": pos,
                        "nfl_team": team_abv,
                        "college": None,
                    }

                    _, fantasy_pts = calculate_stats_from_raw(stats, pos)
                    stat_rows_by_key[(clean_pid, season, week)] = {
                        "player_id": clean_pid,
                        "season": season,
                        "week": week,
                        "game_id": str(game_id)[:64],
                        "fantasy_points": fantasy_pts,
                        "raw_stats": stats,
                        "updated_at": now_utc,
                    }

            # 2. Team Defenses (body.DST)
            dst_map = body.get("DST") or {}
            if isinstance(dst_map, dict):
                def_names = {abv: f"{mascot} D/ST" for abv, mascot in NFL_DEFENSES}
                for key_abv, dst_stats in dst_map.items():
                    if not isinstance(dst_stats, dict):
                        continue
                    abv = (dst_stats.get("teamAbv") or dst_stats.get("team") or str(key_abv)).strip().upper()[:10]
                    if not abv:
                        continue
                    def_pid = f"def_{abv}"[:32]
                    player_stubs[def_pid] = {
                        "id": def_pid,
                        "name": def_names.get(abv, f"{abv} D/ST"),
                        "position": "DEF",
                        "nfl_team": abv,
                        "college": "NFL Defense",
                    }
                    _, def_pts = calculate_stats_from_raw(dst_stats, "DEF")
                    stat_rows_by_key[(def_pid, season, week)] = {
                        "player_id": def_pid,
                        "season": season,
                        "week": week,
                        "game_id": str(game_id)[:64],
                        "fantasy_points": def_pts,
                        "raw_stats": dst_stats,
                        "updated_at": now_utc,
                    }

        _upsert_rows(Player, list(player_stubs.values()), index_elements=["id"], update_cols=None)
        stat_rows = list(stat_rows_by_key.values())
        _upsert_rows(
            PlayerWeeklyStats,
            stat_rows,
            index_elements=["player_id", "season", "week"],
            update_cols=["game_id", "fantasy_points", "raw_stats", "updated_at"],
        )
        db.session.commit()

        return {
            "season": season,
            "week": week,
            "games_processed": games_processed,
            "active_games_count": active_games_count,
            "players_synced": len(stat_rows),
            "api_calls_made": api_calls_made,
            "games_cache_hit": games_cache_hit,
            "boxscore_cache_hits": boxscore_cache_hits,
            "skipped_already_synced": False,
            "errors": errors,
            "monthly_usage": self.get_monthly_usage(),
        }

    def sync_week_if_configured(
        self,
        week: int,
        season: int,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """
        Syncs a week from Tank01 if RAPIDAPI_KEY is configured and within quota;
        gracefully falls back to simulated stats without crashing Advance Season.
        """
        try:
            result = self.sync_week_stats_to_db(week=week, season=season, force_refresh=force_refresh)
            return {"synced_from_tank01": True, **result}
        except Tank01ConfigError:
            ActiveNflGame.query.delete()
            db.session.commit()
            return {
                "synced_from_tank01": False,
                "season": season,
                "week": week,
                "active_games_count": 0,
                "api_calls_made": 0,
                "warning": "Tank01 RAPIDAPI_KEY not configured — using simulated fallback stats.",
                "monthly_usage": self.get_monthly_usage(),
            }
        except (Tank01QuotaExceededError, Tank01APIError) as exc:
            return {
                "synced_from_tank01": False,
                "season": season,
                "week": week,
                "active_games_count": ActiveNflGame.query.count(),
                "api_calls_made": 0,
                "warning": str(exc),
                "monthly_usage": self.get_monthly_usage(),
            }
