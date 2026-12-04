# backend/tests/test_matchup_api.py
import os
import unittest

os.environ["ALLOW_AUTH_BYPASS"] = "true"

from app import create_app
from app.extensions import db
from app.models import Matchup, Player, RosterSlot, WeeklyPerformance
from app.services.scoring_engine import deduplicate_players_in_db, ensure_demo_players_seeded


class TestUltimateFantasyWorkflow(unittest.TestCase):
    def setUp(self):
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

    def _headers(self, user_id: str) -> dict[str, str]:
        return {"X-Test-User-Id": user_id}

    def test_full_league_invite_roster_trivia_stadium_and_past_matchup_flow(self):
        # 1. Login manager & second player
        res1 = self.client.post("/api/v1/account/login", json={"username": "commish", "password": "secret"})
        self.assertEqual(res1.status_code, 201)
        mgr = res1.get_json()["account"]
        self.assertTrue(mgr["player_id"].startswith("P-"))

        res2 = self.client.post("/api/v1/account/login", json={"username": "challenger", "password": "secret"})
        self.assertEqual(res2.status_code, 201)
        p2 = res2.get_json()["account"]

        # Update account username, password, and settings
        upd = self.client.patch(
            "/api/v1/account/me",
            headers=self._headers(mgr["id"]),
            json={
                "username": "commish_updated",
                "current_password": "secret",
                "new_password": "newpassword",
                "settings": {"notifications": False},
            },
        )
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.get_json()["account"]["username"], "commish_updated")
        self.assertFalse(upd.get_json()["account"]["settings"]["notifications"])

        # 2. Manager creates league (gets team + one-time coach)
        create_res = self.client.post(
            "/api/v1/leagues",
            headers=self._headers(mgr["id"]),
            json={"name": "Champions League", "team_name": "Gridiron Gurus", "coach_trait": "qb"},
        )
        self.assertEqual(create_res.status_code, 201)
        league_id = create_res.get_json()["league"]["id"]
        mgr_team_id = create_res.get_json()["team"]["id"]

        # Manager cannot change coach once chosen, but CAN rename team
        bad_coach = self.client.patch(
            f"/api/v1/teams/{mgr_team_id}",
            headers=self._headers(mgr["id"]),
            json={"coach_trait": "running"},
        )
        self.assertEqual(bad_coach.status_code, 400)

        rename_res = self.client.patch(
            f"/api/v1/teams/{mgr_team_id}",
            headers=self._headers(mgr["id"]),
            json={"name": "Gridiron Legends"},
        )
        self.assertEqual(rename_res.status_code, 200)
        self.assertEqual(rename_res.get_json()["team"]["name"], "Gridiron Legends")

        # 3. Manager invites player 2 -> starts as PENDING
        inv_res = self.client.post(
            f"/api/v1/leagues/{league_id}/invites",
            headers=self._headers(mgr["id"]),
            json={"identifier": p2["player_id"]},
        )
        self.assertEqual(inv_res.status_code, 201)
        self.assertEqual(inv_res.get_json()["member"]["status"], "PENDING")

        # Player 2 sees pending invite on Leagues page
        p2_leagues = self.client.get("/api/v1/leagues", headers=self._headers(p2["id"])).get_json()["leagues"]
        self.assertEqual(len(p2_leagues), 1)
        self.assertEqual(p2_leagues[0]["membership_status"], "PENDING")

        # Player 2 accepts invite, setting team name & one-time coaching style
        acc_res = self.client.post(
            f"/api/v1/leagues/{league_id}/accept",
            headers=self._headers(p2["id"]),
            json={"team_name": "Fourth & Long", "coach_trait": "running"},
        )
        self.assertEqual(acc_res.status_code, 200)
        p2_team_id = acc_res.get_json()["team"]["id"]

        # 4. Manager edits roster: searches QBs, assigns one to mgr, blocked from assigning same QB to p2
        avail = self.client.get(
            f"/api/v1/leagues/{league_id}/available-players?slot=QB&search=Allen",
            headers=self._headers(mgr["id"]),
        ).get_json()["players"]
        self.assertTrue(len(avail) >= 1)
        qb_id = avail[0]["id"]

        assign1 = self.client.put(
            f"/api/v1/leagues/{league_id}/teams/{mgr_team_id}/roster",
            headers=self._headers(mgr["id"]),
            json={"slot_code": "QB", "player_id": qb_id},
        )
        self.assertEqual(assign1.status_code, 200)

        assign_conflict = self.client.put(
            f"/api/v1/leagues/{league_id}/teams/{p2_team_id}/roster",
            headers=self._headers(mgr["id"]),
            json={"slot_code": "QB", "player_id": qb_id},
        )
        self.assertEqual(assign_conflict.status_code, 409)

        # Assign a different QB to p2
        all_qbs = self.client.get(
            f"/api/v1/leagues/{league_id}/available-players?slot=QB",
            headers=self._headers(mgr["id"]),
        ).get_json()["players"]
        free_qb = next(p for p in all_qbs if not p["is_rostered"])
        assign2 = self.client.put(
            f"/api/v1/leagues/{league_id}/teams/{p2_team_id}/roster",
            headers=self._headers(mgr["id"]),
            json={"slot_code": "QB", "player_id": free_qb["id"]},
        )
        self.assertEqual(assign2.status_code, 200)

        # 5. Trivia status persistence & credit reward
        tq = self.client.get("/api/v1/trivia/question", headers=self._headers(mgr["id"])).get_json()
        self.assertFalse(tq["attempted"])
        self.assertNotIn("correct_option_index", tq)

        submit = self.client.post(
            "/api/v1/trivia/submit",
            headers=self._headers(mgr["id"]),
            json={"question_id": tq["id"], "selected_option_index": 0},
        )
        self.assertEqual(submit.status_code, 200)
        body = submit.get_json()
        expected_msg = (
            "Trivia answered correctly today" if body["is_correct"] else "Trivia answered incorrectly today"
        )
        self.assertEqual(body["status_message"], expected_msg)

        # Reloading trivia shows exact answered message
        tq2 = self.client.get("/api/v1/trivia/question", headers=self._headers(mgr["id"])).get_json()
        self.assertTrue(tq2["attempted"])
        self.assertEqual(tq2["status_message"], expected_msg)

        # 6. Stadium 2-trivia-question mechanic (mgr starts with 50 pts = 2 credits)
        st_before = self.client.get(
            f"/api/v1/teams/{mgr_team_id}/stadium", headers=self._headers(mgr["id"])
        ).get_json()
        self.assertEqual(st_before["stadium_trivia_progress"], 0)
        self.assertFalse(st_before["stadium_bonus_active"])

        up1 = self.client.post(
            f"/api/v1/teams/{mgr_team_id}/stadium/upgrade",
            headers=self._headers(mgr["id"]),
            json={"upgrade_type": "STADIUM_BONUS"},
        )
        self.assertEqual(up1.status_code, 200)
        self.assertEqual(up1.get_json()["stadium"]["stadium_trivia_progress"], 1)
        self.assertFalse(up1.get_json()["stadium"]["stadium_bonus_active"])

        up2 = self.client.post(
            f"/api/v1/teams/{mgr_team_id}/stadium/upgrade",
            headers=self._headers(mgr["id"]),
            json={"upgrade_type": "STADIUM_BONUS"},
        )
        self.assertEqual(up2.status_code, 200)
        self.assertEqual(up2.get_json()["stadium"]["stadium_trivia_progress"], 2)
        self.assertTrue(up2.get_json()["stadium"]["stadium_bonus_active"])

        # 7. Matchup includes coach & clickable point breakdown
        m_res = self.client.get(
            f"/api/v1/matchups/current?league_id={league_id}",
            headers=self._headers(mgr["id"]),
        )
        self.assertEqual(m_res.status_code, 200)
        m_data = m_res.get_json()
        self.assertEqual(m_data["week"], 1)
        home_or_away = (
            m_data["home_team"] if m_data["home_team"]["id"] == mgr_team_id else m_data["away_team"]
        )
        self.assertEqual(home_or_away["coach"]["id"], "qb")
        self.assertTrue(home_or_away["stadium_bonus_active"])
        self.assertEqual(len(home_or_away["roster"]), 1)
        bd = home_or_away["roster"][0]["score_breakdown"]
        self.assertIsNotNone(bd)
        self.assertTrue(len(bd["stats"]) > 0)
        self.assertEqual(bd["coach_multiplier"], 2.0)
        self.assertEqual(bd["stadium_multiplier"], 1.05)

        # 8. Admin advances week -> Week 1 moves to Past Games in Schedule and is clickable
        adv = self.client.post(
            f"/api/v1/leagues/{league_id}/advance-week",
            headers=self._headers(mgr["id"]),
        )
        self.assertEqual(adv.status_code, 200)
        self.assertEqual(adv.get_json()["current_week"], 2)

        sched = self.client.get(
            f"/api/v1/leagues/{league_id}/schedule",
            headers=self._headers(mgr["id"]),
        ).get_json()
        self.assertEqual(sched["current_week"], 2)
        week1_entry = next(s for s in sched["schedule"] if s["week"] == 1)
        self.assertTrue(week1_entry["is_past"])
        self.assertIn(week1_entry["outcome"], ("W", "L", "T"))

        past_detail = self.client.get(
            f"/api/v1/matchups/{week1_entry['matchup_id']}",
            headers=self._headers(mgr["id"]),
        )
        self.assertEqual(past_detail.status_code, 200)
        self.assertEqual(past_detail.get_json()["status"], "FINAL")

    def test_player_deduplication_and_demo_seeding_prevents_duplicates(self):
        # 1. Legacy p_15 Patrick Mahomes should prevent ensure_demo_players_seeded from inserting p_qb_4
        with self.app.app_context():
            db.session.add(Player(id="p_15", name="Patrick Mahomes", position="QB", nfl_team="KC"))
            db.session.commit()
            ensure_demo_players_seeded()
            mahomes_rows = Player.query.filter_by(name="Patrick Mahomes", position="QB").all()
            self.assertEqual(len(mahomes_rows), 1)

        # 2. If duplicates DO exist (legacy p_15, demo p_qb_4, and Tank01 numeric 3139477),
        # deduplicate_players_in_db merges them into Tank01 ID 3139477 and preserves rosters/performances.
        acct = self.client.post("/api/v1/account/login", json={"username": "dedup_mgr", "password": "pw"}).get_json()["account"]
        h = {"X-Test-User-Id": acct["id"]}
        c_res = self.client.post("/api/v1/leagues", headers=h, json={"name": "Dedup League", "team_name": "Chiefs", "coach_trait": "qb"})
        league_id = c_res.get_json()["league"]["id"]
        team_id = c_res.get_json()["team"]["id"]

        with self.app.app_context():
            db.session.add(Player(id="p_qb_4", name="Patrick Mahomes", position="QB", nfl_team="KC", college="Texas Tech"))
            db.session.add(Player(id="3139477", name="Patrick Mahomes", position="QB", nfl_team="KC"))
            db.session.add(RosterSlot(league_id=league_id, team_id=team_id, slot_code="QB", player_id="p_15"))
            db.session.add(Matchup(id="m_dedup_1", league_id=league_id, week=1, season=2026, home_team_id=team_id, away_team_id=team_id, status="FINAL"))
            db.session.add(WeeklyPerformance(team_id=team_id, matchup_id="m_dedup_1", player_id="p_15", week=1, slot_code="QB", starter=True, base_score=20.0, multiplier=1.0, final_score=20.0))
            db.session.commit()

            res = deduplicate_players_in_db()
            self.assertEqual(res["merged_groups"], 1)
            self.assertEqual(res["deleted_duplicates"], 2)

            remaining = Player.query.filter_by(name="Patrick Mahomes", position="QB").all()
            self.assertEqual(len(remaining), 1)
            self.assertEqual(remaining[0].id, "3139477")
            self.assertEqual(remaining[0].college, "Texas Tech")

            rs = RosterSlot.query.filter_by(league_id=league_id, team_id=team_id, slot_code="QB").first()
            self.assertEqual(rs.player_id, "3139477")
            wp = WeeklyPerformance.query.filter_by(matchup_id="m_dedup_1").first()
            self.assertEqual(wp.player_id, "3139477")

        # 3. Search endpoint returns unique players
        search_res = self.client.get(
            f"/api/v1/leagues/{league_id}/available-players?slot=QB&search=Mahomes",
            headers=h,
        ).get_json()
        self.assertEqual(len(search_res["players"]), 1)
        self.assertTrue(search_res["players"][0]["is_rostered"])

    def test_delete_league_requires_admin_and_cascades_cleanly(self):
        mgr = self.client.post("/api/v1/account/login", json={"username": "del_mgr", "password": "pw"}).get_json()["account"]
        plr = self.client.post("/api/v1/account/login", json={"username": "del_plr", "password": "pw"}).get_json()["account"]
        hm = {"X-Test-User-Id": mgr["id"]}
        hp = {"X-Test-User-Id": plr["id"]}

        c_res = self.client.post(
            "/api/v1/leagues",
            headers=hm,
            json={"name": "Disposable League", "team_name": "Temp A", "coach_trait": "qb"},
        )
        league_id = c_res.get_json()["league"]["id"]
        t_mgr = c_res.get_json()["team"]["id"]

        self.client.post(f"/api/v1/leagues/{league_id}/invites", headers=hm, json={"identifier": plr["player_id"]})
        self.client.post(
            f"/api/v1/leagues/{league_id}/accept",
            headers=hp,
            json={"team_name": "Temp B", "coach_trait": "running"},
        )
        with self.app.app_context():
            ensure_demo_players_seeded()
        self.client.put(
            f"/api/v1/leagues/{league_id}/teams/{t_mgr}/roster",
            headers=hm,
            json={"slot_code": "QB", "player_id": "p_qb_1"},
        )

        # Non-admin cannot delete
        forbidden = self.client.delete(f"/api/v1/leagues/{league_id}", headers=hp)
        self.assertEqual(forbidden.status_code, 403)

        # Admin deletes league -> cascades cleanly
        deleted = self.client.delete(f"/api/v1/leagues/{league_id}", headers=hm)
        self.assertEqual(deleted.status_code, 200)

        mgr_leagues = self.client.get("/api/v1/leagues", headers=hm).get_json()["leagues"]
        self.assertFalse(any(l["id"] == league_id for l in mgr_leagues))

    def test_autofill_rosters_fills_all_slots_with_no_duplicates(self):
        mgr = self.client.post("/api/v1/account/login", json={"username": "auto_mgr", "password": "pw"}).get_json()["account"]
        plr = self.client.post("/api/v1/account/login", json={"username": "auto_plr", "password": "pw"}).get_json()["account"]
        hm = {"X-Test-User-Id": mgr["id"]}
        hp = {"X-Test-User-Id": plr["id"]}

        c_res = self.client.post(
            "/api/v1/leagues",
            headers=hm,
            json={"name": "Auto League", "team_name": "Auto A", "coach_trait": "qb"},
        )
        league_id = c_res.get_json()["league"]["id"]
        t_mgr = c_res.get_json()["team"]["id"]

        self.client.post(f"/api/v1/leagues/{league_id}/invites", headers=hm, json={"identifier": plr["player_id"]})
        acc = self.client.post(
            f"/api/v1/leagues/{league_id}/accept",
            headers=hp,
            json={"team_name": "Auto B", "coach_trait": "running"},
        )
        t_plr = acc.get_json()["team"]["id"]

        res = self.client.post(f"/api/v1/leagues/{league_id}/autofill-rosters", headers=hm, json={})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body["slots_filled"], 18)
        self.assertEqual(body["teams_updated"], 2)

        r1 = self.client.get(f"/api/v1/leagues/{league_id}/teams/{t_mgr}/roster", headers=hm).get_json()["slots"]
        r2 = self.client.get(f"/api/v1/leagues/{league_id}/teams/{t_plr}/roster", headers=hm).get_json()["slots"]
        ids1 = {s["player_id"] for s in r1 if s["player_id"]}
        ids2 = {s["player_id"] for s in r2 if s["player_id"]}
        self.assertEqual(len(ids1), 9)
        self.assertEqual(len(ids2), 9)
        self.assertTrue(ids1.isdisjoint(ids2))

        cur = self.client.get(f"/api/v1/matchups/current?league_id={league_id}", headers=hm).get_json()
        self.assertGreater(cur["home_team"]["score"], 0)
        self.assertGreater(cur["away_team"]["score"], 0)


if __name__ == "__main__":
    unittest.main()
