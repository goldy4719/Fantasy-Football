# backend/tests/test_tank01_cache.py
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

os.environ["ALLOW_AUTH_BYPASS"] = "true"

from app import create_app
from app.extensions import db
from app.models import ActiveNflGame, ApiCache, ApiMonthlyUsage, LeagueState, Player, PlayerWeeklyStats
from app.services.tank01_service import (
    Tank01APIError,
    Tank01ConfigError,
    Tank01QuotaExceededError,
    Tank01Service,
)


class TestTank01CacheAndScoring(unittest.TestCase):
    def setUp(self):
        self._orig_bypass = os.environ.get("ALLOW_AUTH_BYPASS")
        self._orig_key = os.environ.get("RAPIDAPI_KEY")
        os.environ["ALLOW_AUTH_BYPASS"] = "true"
        os.environ["RAPIDAPI_KEY"] = "real_test_key"

        self.app = create_app({
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        if self._orig_bypass is None:
            os.environ.pop("ALLOW_AUTH_BYPASS", None)
        else:
            os.environ["ALLOW_AUTH_BYPASS"] = self._orig_bypass
        if self._orig_key is None:
            os.environ.pop("RAPIDAPI_KEY", None)
        else:
            os.environ["RAPIDAPI_KEY"] = self._orig_key

    def test_build_cache_key_is_deterministic(self):
        k1 = Tank01Service.build_cache_key("/getNFLGamesForWeek", {"week": 12, "season": 2026})
        k2 = Tank01Service.build_cache_key("getNFLGamesForWeek", {"season": "2026", "week": "12"})
        self.assertEqual(k1, k2)
        self.assertEqual(k1, 'getNFLGamesForWeek:{"season":"2026","week":"12"}')

    def test_missing_api_key_raises_config_error(self):
        service = Tank01Service(api_key="YOUR_RAPIDAPI_KEY_HERE", request_delay=0)
        with self.app.app_context():
            with self.assertRaises(Tank01ConfigError):
                service.get_or_fetch("getNFLPlayerList")

    def test_cache_hit_skips_remote_request_and_quota(self):
        service = Tank01Service(api_key="real_test_key", request_delay=0)
        with self.app.app_context():
            now = datetime.now(timezone.utc)
            key = service.build_cache_key("getNFLGamesForWeek", {"week": 12, "season": 2026, "seasonType": "reg"})
            db.session.add(ApiCache(
                cache_key=key,
                endpoint="getNFLGamesForWeek",
                params={"week": "12", "season": "2026", "seasonType": "reg"},
                payload={"statusCode": 200, "body": [{"gameID": "KC@BUF_20261126", "gameStatusCode": "2"}]},
                fetched_at=now,
                expires_at=now + timedelta(days=30),
            ))
            db.session.commit()

            with patch("app.services.tank01_service.httpx.get") as mock_get:
                payload, cache_hit = service.get_games_for_week(week=12, season=2026)
                self.assertTrue(cache_hit)
                self.assertEqual(payload["body"][0]["gameID"], "KC@BUF_20261126")
                mock_get.assert_not_called()
                self.assertEqual(service.get_monthly_usage()["requests_used"], 0)

    def test_boxscore_sends_fantasy_points_false_and_caches_final_permanently(self):
        service = Tank01Service(api_key="real_test_key", request_delay=0)
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "statusCode": 200,
            "body": {"gameStatusCode": "2", "playerStats": {}},
        }
        mock_response.raise_for_status.return_value = None

        with self.app.app_context():
            with patch("app.services.tank01_service.httpx.get", return_value=mock_response) as mock_get:
                payload, cache_hit = service.get_box_score("KC@BUF_20261126")
                self.assertFalse(cache_hit)
                self.assertEqual(payload["body"]["gameStatusCode"], "2")

                _, kwargs = mock_get.call_args
                self.assertEqual(kwargs["params"]["fantasyPoints"], "false")
                self.assertEqual(service.get_monthly_usage()["requests_used"], 1)

                cached = ApiCache.query.first()
                exp = cached.expires_at
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                self.assertTrue((exp - datetime.now(timezone.utc)) > timedelta(days=365 * 5))

                # Even force_refresh=True should NOT refetch a permanently cached final game
                payload2, hit2 = service.get_box_score("KC@BUF_20261126", force_refresh=True)
                self.assertTrue(hit2)
                self.assertEqual(mock_get.call_count, 1)

    def test_monthly_quota_cap_blocks_outbound_requests_and_uses_stale_cache(self):
        service = Tank01Service(api_key="real_test_key", monthly_limit=2, request_delay=0)
        mock_response = MagicMock()
        mock_response.json.return_value = {"statusCode": 200, "body": [{"gameID": "G1"}]}
        mock_response.raise_for_status.return_value = None

        with self.app.app_context():
            with patch("app.services.tank01_service.httpx.get", return_value=mock_response) as mock_get:
                service.get_or_fetch("ep1")
                service.get_or_fetch("ep2")
                self.assertEqual(service.get_monthly_usage()["requests_used"], 2)
                self.assertEqual(service.get_monthly_usage()["remaining"], 0)

                # 3rd distinct uncached call must be blocked before calling httpx.get
                with self.assertRaises(Tank01QuotaExceededError):
                    service.get_or_fetch("ep3")
                self.assertEqual(mock_get.call_count, 2)

                # If ep1 expires in cache, quota exceeded should still serve stale cached payload
                c1 = ApiCache.query.filter_by(cache_key="ep1").first()
                c1.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
                db.session.commit()

                payload, hit = service.get_or_fetch("ep1")
                self.assertTrue(hit)
                self.assertEqual(payload["body"][0]["gameID"], "G1")
                self.assertEqual(mock_get.call_count, 2)

    def test_sync_week_computes_points_from_raw_stats_and_dst_and_skips_resync(self):
        service = Tank01Service(api_key="real_test_key", request_delay=0)

        games_payload = {
            "statusCode": 200,
            "body": [{"gameID": "KC@BUF_20261126", "gameStatusCode": "2"}],
        }
        box_payload = {
            "statusCode": 200,
            "body": {
                "gameStatusCode": "2",
                "playerStats": {
                    "3918298": {
                        "longName": "Josh Allen",
                        "pos": "QB",
                        "teamAbv": "BUF",
                        # Passing: 250*0.04=10 + 2*4=8 - 1*2=-2 => 16
                        # Rushing: 30*0.1=3 - 1 fumble*-2 => 1; total = 17.0
                        "Passing": {"passYds": "250", "passTD": "2", "int": "1"},
                        "Rushing": {"rushYds": "30", "rushTD": "0"},
                        "Fumbles": {"fumblesLost": "1"},
                    },
                },
                "DST": {
                    "BUF": {
                        "teamAbv": "BUF",
                        # 3 sacks (3) + 1 INT (2) + 14 pts allowed (+1) => 6.0
                        "sacks": "3",
                        "interceptions": "1",
                        "ptsAllowed": "14",
                    }
                },
            },
        }

        def fake_get(url, headers=None, params=None, timeout=15.0):
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            if "getNFLGamesForWeek" in url:
                resp.json.return_value = games_payload
            else:
                resp.json.return_value = box_payload
            return resp

        with self.app.app_context():
            with patch("app.services.tank01_service.httpx.get", side_effect=fake_get) as mock_get:
                res = service.sync_week_stats_to_db(week=8, season=2026)
                self.assertEqual(res["games_processed"], 1)
                self.assertEqual(res["players_synced"], 2)  # Josh Allen + BUF D/ST
                self.assertEqual(res["api_calls_made"], 2)
                self.assertFalse(res["skipped_already_synced"])

                qb_stat = PlayerWeeklyStats.query.filter_by(player_id="3918298", week=8).first()
                self.assertIsNotNone(qb_stat)
                self.assertEqual(qb_stat.fantasy_points, 17.0)

                def_stat = PlayerWeeklyStats.query.filter_by(player_id="def_BUF", week=8).first()
                self.assertIsNotNone(def_stat)
                self.assertEqual(def_stat.fantasy_points, 6.0)

                # Calling sync_week_stats_to_db again without force=True makes 0 API calls
                res2 = service.sync_week_stats_to_db(week=8, season=2026)
                self.assertTrue(res2["skipped_already_synced"])
                self.assertEqual(res2["api_calls_made"], 0)
                self.assertEqual(mock_get.call_count, 2)

    def test_past_week_route_never_calls_rapidapi(self):
        with self.app.app_context():
            db.session.add(LeagueState(current_week=5, season=2026, is_active=True))
            db.session.commit()

        with patch("app.services.tank01_service.httpx.get") as mock_get:
            # Week 3 < current_week 5 -> db_only=True -> must not call httpx.get
            res = self.client.get("/api/v1/nfl/games?week=3&season=2026")
            self.assertEqual(res.status_code, 502)
            mock_get.assert_not_called()

    def test_api_cache_is_expired_logic(self):
        now = datetime.now(timezone.utc)
        fresh = ApiCache(
            cache_key="k1",
            endpoint="getNFLTeams",
            payload={},
            fetched_at=now,
            expires_at=now + timedelta(minutes=10),
        )
        stale = ApiCache(
            cache_key="k2",
            endpoint="getNFLTeams",
            payload={},
            fetched_at=now - timedelta(hours=2),
            expires_at=now - timedelta(minutes=1),
        )
        self.assertFalse(fresh.is_expired())
        self.assertTrue(stale.is_expired())

    def test_advance_season_replaces_active_nfl_games_and_preserves_all_season_scores(self):
        # 1. Create manager & second user
        u1 = self.client.post("/api/v1/account/login", json={"username": "mgr_adv", "password": "pw"}).get_json()["account"]
        u2 = self.client.post("/api/v1/account/login", json={"username": "plr_adv", "password": "pw"}).get_json()["account"]

        h1 = {"X-Test-User-Id": u1["id"]}
        h2 = {"X-Test-User-Id": u2["id"]}

        # 2. Create league & invite second user
        c_res = self.client.post(
            "/api/v1/leagues",
            headers=h1,
            json={"name": "Season Flow League", "team_name": "Alpha", "coach_trait": "qb"},
        )
        self.assertEqual(c_res.status_code, 201)
        league_id = c_res.get_json()["league"]["id"]
        t1_id = c_res.get_json()["team"]["id"]

        self.client.post(f"/api/v1/leagues/{league_id}/invites", headers=h1, json={"identifier": u2["player_id"]})
        acc = self.client.post(
            f"/api/v1/leagues/{league_id}/accept",
            headers=h2,
            json={"team_name": "Beta", "coach_trait": "running"},
        )
        t2_id = acc.get_json()["team"]["id"]

        # Seed two QBs & two DEFs and assign them
        with self.app.app_context():
            db.session.add(Player(id="qb_1", name="QB One", position="QB", nfl_team="BUF"))
            db.session.add(Player(id="qb_2", name="QB Two", position="QB", nfl_team="KC"))
            db.session.add(Player(id="def_BUF", name="Bills D/ST", position="DEF", nfl_team="BUF"))
            db.session.add(Player(id="def_KC", name="Chiefs D/ST", position="DEF", nfl_team="KC"))
            db.session.commit()

        self.client.put(f"/api/v1/leagues/{league_id}/teams/{t1_id}/roster", headers=h1, json={"slot_code": "QB", "player_id": "qb_1"})
        self.client.put(f"/api/v1/leagues/{league_id}/teams/{t1_id}/roster", headers=h1, json={"slot_code": "DEF", "player_id": "def_BUF"})
        self.client.put(f"/api/v1/leagues/{league_id}/teams/{t2_id}/roster", headers=h1, json={"slot_code": "QB", "player_id": "qb_2"})
        self.client.put(f"/api/v1/leagues/{league_id}/teams/{t2_id}/roster", headers=h1, json={"slot_code": "DEF", "player_id": "def_KC"})

        def fake_get(url, headers=None, params=None, timeout=15.0):
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            params = params or {}
            if "getNFLGamesForWeek" in url:
                wk = str(params.get("week"))
                resp.json.return_value = {
                    "statusCode": 200,
                    "body": [{"gameID": f"BUF@KC_W{wk}", "home": "KC", "away": "BUF", "gameStatusCode": "2"}],
                }
            else:
                gid = str(params.get("gameID"))
                if gid == "BUF@KC_W1":
                    # qb_1 = 200*0.04 + 2*4 = 16.0; qb_2 = 100*0.04 = 4.0
                    # def_BUF = 2 sacks = 2.0; def_KC = 1 sack = 1.0
                    resp.json.return_value = {
                        "statusCode": 200,
                        "body": {
                            "gameStatusCode": "2",
                            "playerStats": {
                                "qb_1": {"longName": "QB One", "pos": "QB", "teamAbv": "BUF", "Passing": {"passYds": "200", "passTD": "2"}},
                                "qb_2": {"longName": "QB Two", "pos": "QB", "teamAbv": "KC", "Passing": {"passYds": "100", "passTD": "0"}},
                            },
                            "DST": {
                                "BUF": {"teamAbv": "BUF", "sacks": "2"},
                                "KC": {"teamAbv": "KC", "sacks": "1"},
                            },
                        },
                    }
                else:
                    # Week 2: qb_1 = 300*0.04 = 12.0; qb_2 = 250*0.04 + 1*4 = 14.0
                    resp.json.return_value = {
                        "statusCode": 200,
                        "body": {
                            "gameStatusCode": "2",
                            "playerStats": {
                                "qb_1": {"longName": "QB One", "pos": "QB", "teamAbv": "BUF", "Passing": {"passYds": "300", "passTD": "0"}},
                                "qb_2": {"longName": "QB Two", "pos": "QB", "teamAbv": "KC", "Passing": {"passYds": "250", "passTD": "1"}},
                            },
                            "DST": {
                                "BUF": {"teamAbv": "BUF", "sacks": "4"},
                                "KC": {"teamAbv": "KC", "sacks": "0"},
                            },
                        },
                    }
            return resp

        with patch("app.services.tank01_service.httpx.get", side_effect=fake_get) as mock_get:
            # 3. Sync Week 1
            s1 = self.client.post(f"/api/v1/leagues/{league_id}/sync-week", headers=h1)
            self.assertEqual(s1.status_code, 200)
            self.assertTrue(s1.get_json()["sync"]["synced_from_tank01"])

            with self.app.app_context():
                active_ids = [g.game_id for g in ActiveNflGame.query.all()]
                self.assertEqual(active_ids, ["BUF@KC_W1"])

            # 4. Advance Season -> Week 2 (finalizes Week 1, drops W1 from nfl_games, pulls W2 & scores W2)
            adv = self.client.post(f"/api/v1/leagues/{league_id}/advance-week", headers=h1)
            self.assertEqual(adv.status_code, 200)
            adv_data = adv.get_json()
            self.assertEqual(adv_data["previous_week"], 1)
            self.assertEqual(adv_data["current_week"], 2)
            self.assertTrue(adv_data["next_week_sync"]["synced_from_tank01"])

            with self.app.app_context():
                # Active nfl_games now holds ONLY Week 2 games (Week 1 removed)
                active_ids = [g.game_id for g in ActiveNflGame.query.all()]
                self.assertEqual(active_ids, ["BUF@KC_W2"])

                # player_weekly_stats preserves BOTH Week 1 and Week 2 for the whole season
                w1_stat = PlayerWeeklyStats.query.filter_by(player_id="qb_1", week=1).first()
                w2_stat = PlayerWeeklyStats.query.filter_by(player_id="qb_1", week=2).first()
                self.assertEqual(w1_stat.fantasy_points, 16.0)
                self.assertEqual(w2_stat.fantasy_points, 12.0)

            calls_after_advance = mock_get.call_count

            # 5. Viewing Week 1 past matchup & schedule makes ZERO Tank01 API calls
            sched = self.client.get(f"/api/v1/leagues/{league_id}/schedule", headers=h1).get_json()
            w1_entry = next(item for item in sched["schedule"] if item["week"] == 1)
            self.assertTrue(w1_entry["is_past"])

            w1_detail = self.client.get(f"/api/v1/matchups/{w1_entry['matchup_id']}", headers=h1).get_json()
            self.assertEqual(w1_detail["status"], "FINAL")
            # Alpha (t1) has QB Coach (2.0x on QB) + default attrition (0.95x):
            # qb_1 = 16 * 2.0 * 0.95 = 30.40; def_BUF = 2 * 1.0 * 0.95 = 1.90 => 32.30
            alpha_w1 = w1_detail["home_team"] if w1_detail["home_team"]["id"] == t1_id else w1_detail["away_team"]
            self.assertAlmostEqual(alpha_w1["score"], 32.3, places=1)

            # Week 2 current matchup is populated with Week 2 Tank01 scores
            w2_cur = self.client.get(f"/api/v1/matchups/current?league_id={league_id}", headers=h1).get_json()
            self.assertEqual(w2_cur["week"], 2)
            alpha_w2 = w2_cur["home_team"] if w2_cur["home_team"]["id"] == t1_id else w2_cur["away_team"]
            # qb_1 = 12 * 2.0 * 0.95 = 22.80; def_BUF = 4 * 0.95 = 3.80 => 26.60
            self.assertAlmostEqual(alpha_w2["score"], 26.6, places=1)

            self.assertEqual(mock_get.call_count, calls_after_advance)


if __name__ == "__main__":
    unittest.main()
