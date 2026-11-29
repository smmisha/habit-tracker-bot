import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import asyncio
from datetime import datetime, timedelta, date, timezone
import unittest
from unittest.mock import AsyncMock, patch, MagicMock

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy import select, and_

from database.models import Base, User, CheckInLog, RelapseLog, SlipEvent, JournalEntry, RecoveryTask, UserPlan
from database.db_helper import db_helper, DatabaseHelper
from handlers.checkin import is_on_time
from handlers.tracker import format_timedelta, execute_relapse_reset
from config.config import settings
import hmac
import hashlib
import json
from urllib.parse import urlencode
from main import create_web_app, validate_telegram_init_data

class TestApiAndBusinessLogic(AioHTTPTestCase):
    async def setUpAsync(self):
        await super().setUpAsync()
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            
        self.session_factory = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False
        )
        self.orig_engine = db_helper.engine
        self.orig_factory = db_helper.session_factory
        db_helper.engine = self.engine
        db_helper.session_factory = self.session_factory
        
        # Add test user
        self.user_id = 999001
        async with self.session_factory() as session:
            user = User(
                id=self.user_id,
                username="tester",
                first_name="Test User",
                streak_start=datetime.now() - timedelta(days=5),
                total_relapses=1,
                checkin_time="21:00",
                partner_username="partner123"
            )
            session.add(user)
            await session.commit()

    async def tearDownAsync(self):
        db_helper.engine = self.orig_engine
        db_helper.session_factory = self.orig_factory
        await self.engine.dispose()
        await super().tearDownAsync()

    async def get_application(self):
        return create_web_app()

    async def test_ping(self):
        resp = await self.client.request("GET", "/")
        self.assertEqual(resp.status, 200)
        text = await resp.text()
        self.assertEqual(text, "OK")

    async def test_stats_rejects_non_positive_id(self):
        resp = await self.client.request("GET", "/api/stats", headers=self._auth(-5))
        self.assertEqual(resp.status, 401)

    async def test_stats_nonexistent_user(self):
        resp = await self.client.request("GET", "/api/stats", headers=self._auth(111222))
        self.assertEqual(resp.status, 404)
        data = await resp.json()
        self.assertIn("User not found", data.get("error", ""))

    async def test_stats_success(self):
        resp = await self.client.request("GET", "/api/stats", headers=self._auth())
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertIn("streak_str", data)
        self.assertIn("total_relapses", data)
        self.assertEqual(data["total_relapses"], 1)
        self.assertIn("calendar_days", data)
        self.assertEqual(len(data["calendar_days"]), 30)
        self.assertIn("settings", data)
        self.assertEqual(data["settings"]["checkin_time"], "21:00")

    async def test_journal_empty_or_short(self):
        resp = await self.client.request("POST", "/api/journal", headers=self._auth(), json={
            "content": "abc"
        })
        self.assertEqual(resp.status, 400)
        data = await resp.json()
        self.assertIn("слишком короткая", data.get("error", ""))

    async def test_journal_too_long(self):
        long_content = "x" * 2005
        resp = await self.client.request("POST", "/api/journal", headers=self._auth(), json={
            "content": long_content
        })
        self.assertEqual(resp.status, 400)
        data = await resp.json()
        self.assertIn("слишком длинная", data.get("error", ""))

    async def test_journal_save_success(self):
        with patch("main.bot.send_message", new_callable=AsyncMock):
            resp = await self.client.request("POST", "/api/journal", headers=self._auth(), json={
                "content": "Сегодня был прекрасный день без компромиссов."
            })
            self.assertEqual(resp.status, 200)
            data = await resp.json()
            self.assertTrue(data.get("success"))

        async with self.session_factory() as session:
            result = await session.execute(
                select(JournalEntry).where(JournalEntry.user_id == self.user_id)
            )
            entries = result.scalars().all()
            self.assertEqual(len(entries), 1)
            self.assertIn("прекрасный день", entries[0].content)

    async def test_relapse_api_no_crash(self):
        """Verify /api/relapse executes reset cleanly without notifying partner"""
        with patch("main.bot.send_message", new_callable=AsyncMock) as mock_send, \
             patch("services.userbot_client.userbot.send_message_to_partner", new_callable=AsyncMock) as mock_partner:
            resp = await self.client.request("POST", "/api/relapse", headers=self._auth(), json={
                "trigger_reason": "Стресс на работе"
            })
            self.assertEqual(resp.status, 200)
            data = await resp.json()
            self.assertTrue(data.get("success"))
            self.assertFalse(data.get("confession_pending"))
            mock_partner.assert_not_called()
            mock_send.assert_awaited()

        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            self.assertEqual(user.total_relapses, 2)
            
            # Check slip event created without automatic partner alert
            slips = (await session.execute(select(SlipEvent).where(SlipEvent.user_id == self.user_id))).scalars().all()
            self.assertEqual(len(slips), 1)
            self.assertFalse(slips[0].notified_partner)

    async def _recovery_tasks(self):
        async with self.session_factory() as session:
            return (await session.execute(select(RecoveryTask).order_by(RecoveryTask.id))).scalars().all()

    async def _add_task(self, user_id=None, hours_ago=0):
        created = datetime.now() - timedelta(hours=hours_ago)
        async with self.session_factory() as session:
            task = RecoveryTask(user_id=user_id or self.user_id, created_at=created,
                                due_at=created + timedelta(hours=24),
                                article_url="https://wol.jw.org/ru/wol/d/r2/lp-u/2019447",
                                article_title="Как не угодить в ловушку Сатаны")
            session.add(task)
            await session.commit()
            return task.id

    async def _submit(self, task_id, summary, headers=None):
        resp = await self.client.request(
            "POST", "/api/recovery_task", headers=self._auth() if headers is None else headers,
            json={"task_id": task_id, "summary": summary},
        )
        return resp.status, await resp.json()

    _SUMMARY = (
        "Статья объясняет, почему порнография разрушает покой и дружбу с Богом. Особенно запомнилось, "
        "что решение нужно принять заранее, а не в минуту искушения. Я буду класть телефон в другой "
        "комнате, молиться перед сном и честно говорить другу, когда мне трудно."
    )

    async def test_relapse_api_creates_task_and_shows_it_in_stats(self):
        resp = await self.client.request("GET", "/api/stats", headers=self._auth())
        self.assertIsNone((await resp.json())["recovery_task"])

        with patch("main.bot.send_message", new_callable=AsyncMock) as send:
            await self.client.request("POST", "/api/relapse", headers=self._auth(),
                                      json={"trigger_reason": "Искушение в интернете"})
        texts = [call.kwargs["text"] for call in send.await_args_list]
        self.assertEqual(len(texts), 2)
        self.assertIn("выполни задание ниже", texts[0])
        self.assertIn("Задание на сутки", texts[1])

        task = (await self._recovery_tasks())[0]
        resp = await self.client.request("GET", "/api/stats", headers=self._auth())
        data = (await resp.json())["recovery_task"]
        self.assertEqual((data["id"], data["title"], data["url"]), (task.id, task.article_title, task.article_url))
        self.assertEqual((data["hours_left"], data["overdue"]), (24, False))
        self.assertIsNotNone(datetime.fromisoformat(data["due_at"]).utcoffset())

    async def test_recovery_task_api_statuses(self):
        async with self.session_factory() as session:
            session.add(User(id=999002, first_name="Other"))
            await session.commit()
        foreign = await self._add_task(user_id=999002)
        own = await self._add_task()

        self.assertEqual((await self._submit(own, self._SUMMARY, headers={}))[0], 401)
        self.assertEqual((await self._submit(foreign, self._SUMMARY))[0], 404)
        self.assertEqual((await self._submit(own + 100, self._SUMMARY))[0], 404)
        status, data = await self._submit(own, "Коротко.")
        self.assertEqual(status, 400)
        self.assertIn("Пока коротко", data["error"])
        for bad_id, bad_summary in (("1", self._SUMMARY), (own, None), (True, self._SUMMARY)):
            self.assertEqual((await self._submit(bad_id, bad_summary))[0], 400)

        self.assertEqual(await self._submit(own, self._SUMMARY), (200, {"success": True, "late": False}))
        self.assertEqual((await self._submit(own, self._SUMMARY))[0], 409)
        self.assertEqual([task.status for task in await self._recovery_tasks()], ["open", "done"])

    async def test_recovery_task_api_marks_late_submission(self):
        task_id = await self._add_task(hours_ago=30)
        resp = await self.client.request("GET", "/api/stats", headers=self._auth())
        data = (await resp.json())["recovery_task"]
        self.assertEqual((data["hours_left"], data["overdue"]), (0, True))
        self.assertEqual(await self._submit(task_id, self._SUMMARY), (200, {"success": True, "late": True}))

    async def _post(self, path, payload, headers=None):
        resp = await self.client.request(
            "POST", path, headers=self._auth() if headers is None else headers, json=payload
        )
        return resp.status, await resp.json()

    async def test_plans_api(self):
        self.assertEqual((await self._post("/api/plans", {"kind": "reason", "text": "Ради семьи"}, {}))[0], 401)
        self.assertEqual((await self._post("/api/plans/delete", {"plan_id": 1}, {}))[0], 401)
        for payload in (
            {"kind": "other", "text": "план"}, {"kind": "reason"}, {"kind": "reason", "text": 5},
            {"kind": ["reason"], "text": "план"}, {"kind": "reason", "text": "  "},
            {"kind": "reason", "text": "я" * 301}, ["reason"],
        ):
            with self.subTest(payload=payload):
                self.assertEqual((await self._post("/api/plans", payload))[0], 400)

        for number in range(5):
            status, data = await self._post("/api/plans", {"kind": "reason", "text": f"причина {number}"})
            self.assertEqual(status, 200)
        self.assertEqual([p["text"] for p in data["plans"]["reason"]], [f"причина {i}" for i in range(5)])
        self.assertEqual((await self._post("/api/plans", {"kind": "reason", "text": "шестая"}))[0], 409)

        stats = await (await self.client.request("GET", "/api/stats", headers=self._auth())).json()
        self.assertEqual(stats["plans"], data["plans"])

        first = data["plans"]["reason"][0]["id"]
        for payload in ({}, {"plan_id": "1"}, {"plan_id": True}):
            self.assertEqual((await self._post("/api/plans/delete", payload))[0], 400)
        async with self.session_factory() as session:
            session.add(User(id=999002, first_name="Other"))
            session.add(UserPlan(id=500, user_id=999002, kind="reason", text="чужая"))
            await session.commit()
        self.assertEqual((await self._post("/api/plans/delete", {"plan_id": 500}))[0], 404)
        status, data = await self._post("/api/plans/delete", {"plan_id": first})
        self.assertEqual((status, len(data["plans"]["reason"])), (200, 4))
        self.assertEqual((await self._post("/api/plans/delete", {"plan_id": first}))[0], 404)

    async def test_sos_start_returns_cards_without_ai(self):
        async with self.session_factory() as session:
            session.add(RelapseLog(user_id=self.user_id, timestamp=datetime.now(),
                                   trigger_reason="Искушение в интернете"))
            session.add(UserPlan(user_id=self.user_id, kind="if_then", text="Если тянет, то на кухню"))
            await session.commit()
        with patch("services.ai_service.ai_service._call_gemini", new_callable=AsyncMock) as gemini:
            status, data = await self._post("/api/panic", {"action": "start"})
        gemini.assert_not_awaited()
        self.assertEqual(status, 200)
        cards = data["guidelines"]
        self.assertEqual([c["title"] for c in cards], ["Убери источник", "Пережди волну", "Мой план"])
        self.assertIn("Если тянет, то на кухню", cards[2]["description"])
        self.assertTrue(all(c["description"] and c["source"] for c in cards))

    async def test_stats_returns_relapse_timing(self):
        async with self.session_factory() as session:
            session.add(RelapseLog(user_id=self.user_id, timestamp=datetime.now(), trigger_reason="Другое: раз"))
            session.add(RelapseLog(user_id=self.user_id, timestamp=datetime.now(), is_late_mark=True))
            await session.commit()
        data = await (await self.client.request("GET", "/api/stats", headers=self._auth())).json()
        timing = data["relapse_timing"]
        self.assertEqual((timing["total"], timing["late_excluded"]), (1, 1))
        self.assertEqual((len(timing["parts"]), len(timing["weekdays"])), (4, 7))
        self.assertEqual(data["triggers"], {"Другая причина": 1})

    async def test_panic_invalid_action(self):
        resp = await self.client.request("POST", "/api/panic", headers=self._auth(), json={
            "action": "unknown_action"
        })
        self.assertEqual(resp.status, 400)

    async def test_panic_initiate(self):
        resp = await self.client.request("POST", "/api/panic", headers=self._auth(), json={
            "action": "initiate"
        })
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data.get("success"))

    async def test_panic_failed_preserves_streak_no_relapse(self):
        """Verify action=failed in /api/panic does NOT reset streak and redirects to spiritual help"""
        async with self.session_factory() as session:
            user_before = await session.get(User, self.user_id)
            initial_streak_start = user_before.streak_start
            initial_relapses = user_before.total_relapses

        with patch("main.bot.send_message", new_callable=AsyncMock):
            resp = await self.client.request("POST", "/api/panic", headers=self._auth(), json={
                "action": "failed",
                "trigger_reason": "Сильная тяга ночью"
            })
            self.assertEqual(resp.status, 200)
            data = await resp.json()
            self.assertTrue(data.get("success"))
            self.assertFalse(data.get("relapse"))

        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            # Streak and relapses must remain intact
            self.assertEqual(user.total_relapses, initial_relapses)
            self.assertEqual(user.streak_start, initial_streak_start)

    def test_panic_clean_launcher(self):
        from config.config import settings
        from handlers.panic import router
        # Verify router exists and has panic command
        self.assertIsNotNone(router)

    async def test_accept_covenant_invalid_payload(self):
        resp = await self.client.request("POST", "/api/accept_covenant", headers=self._auth(), data="not json")
        self.assertEqual(resp.status, 400)

    async def test_accept_covenant_success(self):
        resp = await self.client.request("POST", "/api/accept_covenant", headers=self._auth(), json={
            "mode": "restart"
        })
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data.get("success"))

    def test_purity_covenant_conscience_rules_and_no_timer_lock(self):
        covenant_html = (Path(__file__).parent.parent / "webapp" / "purity_covenant_jw_v2.html").read_text(encoding="utf-8")
        # No timer lock or old partner ID / 3-relapse loophole
        self.assertNotIn("timeRemaining = 180", covenant_html)
        self.assertNotIn("693 656 777", covenant_html)
        self.assertNotIn("три раза подряд", covenant_html)
        # Key conscience rules present
        self.assertIn("Колоссянам 3:5", covenant_html)
        self.assertIn("не считается срывом", covenant_html)
        self.assertIn("продолжил смотреть", covenant_html)
        self.assertIn("в течение недели", covenant_html.lower())
        self.assertIn("не обязательно", covenant_html)
        self.assertIn("основной посыл", covenant_html.lower())
        self.assertIn("порнографии", covenant_html.lower())
        self.assertIn("что именно я запомнил", covenant_html.lower())
        main_goal = next(line for line in covenant_html.splitlines() if "основной посыл" in line)
        self.assertNotIn("мастурбац", main_goal.lower())
        self.assertIn("Чтобы не дойти до искушения", covenant_html)
        self.assertIn("В течение суток", covenant_html)
        self.assertNotIn("Притчи 24:16", covenant_html)

    async def test_webapp_no_cache_headers_and_dashboard_redirect(self):
        resp = await self.client.request("GET", "/dashboard", allow_redirects=False)
        self.assertEqual(resp.status, 302)
        self.assertIn("/webapp/index.html?v=", resp.headers.get("Location", ""))
        self.assertIn("no-store", resp.headers.get("Cache-Control", ""))

        cov_resp = await self.client.request("GET", "/webapp/purity_covenant_jw_v2.html?mode=restart")
        self.assertEqual(cov_resp.status, 200)
        self.assertIn("no-store", cov_resp.headers.get("Cache-Control", ""))
        self.assertEqual(cov_resp.headers.get("Pragma"), "no-cache")

    async def test_spiritual_reflection_rejects_shallow_and_saves_sincere(self):
        # 1. Generic shallow boilerplate should be rejected softly without saving
        resp_shallow = await self.client.request("POST", "/api/spiritual_reflection", headers=self._auth(), json={
            "article_title": "Что говорит Библия о порнографии?",
            "reflection_text": "порно это плохо и грех",
            "round": 1
        })
        self.assertEqual(resp_shallow.status, 200)
        shallow_data = await resp_shallow.json()
        self.assertFalse(shallow_data.get("accepted"))

        # 2. Sincere takeaway with verses should save into JournalEntry and append cleanly
        async with self.session_factory() as session:
            session.add(JournalEntry(
                user_id=self.user_id,
                entry_date=date.today(),
                content="Утренняя заметка перед работой."
            ))
            await session.commit()

        sincere_text = (
            "Запомнился Притчи 4:23 про то, как важно хранить сердце с самого начала. "
            "Из статьи понял, что нельзя торговаться со взглядом в первые секунды."
        )
        with patch("services.ai_service.ai_service._call_gemini", new_callable=AsyncMock, return_value='{"accepted": true, "feedback": "Отличный искренний вывод!"}'), \
             patch("main.bot.send_message", new_callable=AsyncMock):
            resp_ok = await self.client.request("POST", "/api/spiritual_reflection", headers=self._auth(), json={
                "article_title": "Что говорит Библия о порнографии?",
                "reflection_text": sincere_text,
                "round": 1
            })
            self.assertEqual(resp_ok.status, 200)
            ok_data = await resp_ok.json()
            self.assertTrue(ok_data.get("accepted"))

        async with self.session_factory() as session:
            entries = (await session.execute(select(JournalEntry).where(JournalEntry.user_id == self.user_id))).scalars().all()
            self.assertEqual(len(entries), 1)
            self.assertIn("Утренняя заметка", entries[0].content)
            self.assertIn("Притчи 4:23", entries[0].content)

    async def test_spiritual_help(self):
        resp = await self.client.request("GET", "/api/spiritual_help", headers=self._auth())
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data.get("ok"))
        self.assertTrue(data.get("success"))
        self.assertTrue(len(data.get("spiritual_thought", "")) > 0)
        self.assertTrue(len(data.get("spiritual_action", "")) > 0)
        primary = data.get("primary_material")
        self.assertIsNotNone(primary)
        self.assertIn("title", primary)
        self.assertIn("url", primary)
        self.assertTrue(primary["url"].startswith("http"))
        self.assertTrue("jw.org" in primary["url"] or "wol.jw.org" in primary["url"])

    async def test_spiritual_help_post_sexting(self):
        resp = await self.client.request("POST", "/api/spiritual_help", headers=self._auth(), json={
            "temptation_type": "sexting"
        })
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data.get("ok"))
        self.assertEqual(data.get("temptation_type"), "sexting")
        primary = data.get("primary_material")
        self.assertIsNotNone(primary)
        self.assertIn("секстинг", primary["title"].lower())
        self.assertTrue("wol.jw.org/ru/wol/d/r2/lp-u/502013360" in primary["url"])

    async def test_spiritual_help_post_custom_notes(self):
        resp = await self.client.request("POST", "/api/spiritual_help", headers=self._auth(), json={
            "user_notes": "Увидел фото знакомой девушки, очень хочу переспать"
        })
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data.get("ok"))
        self.assertEqual(data.get("temptation_type"), "premarital_sex")
        primary = data.get("primary_material")
        self.assertIsNotNone(primary)
        self.assertTrue("wol.jw.org" in primary["url"])

    async def test_spiritual_help_round_2(self):
        resp = await self.client.request("POST", "/api/spiritual_help", headers=self._auth(), json={
            "temptation_type": "porn",
            "round": 2
        })
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data.get("ok"))
        self.assertEqual(data.get("round"), 2)
        primary = data.get("primary_material")
        self.assertIsNotNone(primary)
        self.assertTrue("102007444" in primary["url"])

    async def test_spiritual_help_multi_select(self):
        resp = await self.client.request("POST", "/api/spiritual_help", headers=self._auth(), json={
            "temptation_types": ["sexting", "porn"]
        })
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data.get("ok"))
        self.assertIn("sexting", data.get("temptation_types"))
        self.assertIn("porn", data.get("temptation_types"))
        self.assertIn("Секстинг", data.get("temptation_title"))
        self.assertIn("Порнография", data.get("temptation_title"))
        materials = data.get("materials")
        self.assertIsNotNone(materials)
        self.assertEqual(len(materials), 2)
        urls = [m["url"] for m in materials]
        self.assertTrue(any("502013360" in u for u in urls))
        self.assertTrue(any("2019447" in u for u in urls))

    async def test_panic_partner_contacted_preserves_streak(self):
        async with self.session_factory() as session:
            user_before = await session.get(User, self.user_id)
            initial_streak_start = user_before.streak_start
            initial_relapses = user_before.total_relapses

        resp = await self.client.request("POST", "/api/panic", headers=self._auth(), json={
            "action": "partner_contacted"
        })
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data.get("success"))

        async with self.session_factory() as session:
            user_after = await session.get(User, self.user_id)
            self.assertEqual(user_after.streak_start, initial_streak_start)
            self.assertEqual(user_after.total_relapses, initial_relapses)


    def test_is_on_time_logic(self):
        scheduled = "21:00"
        base_time = datetime(2026, 6, 1, 21, 0, 0)
        
        # Exactly on time
        self.assertTrue(is_on_time(base_time, scheduled))
        # 4 minutes early
        self.assertTrue(is_on_time(base_time - timedelta(minutes=4), scheduled))
        # 5 minutes late (boundary)
        self.assertTrue(is_on_time(base_time + timedelta(minutes=5), scheduled))
        # 6 minutes late (outside window)
        self.assertFalse(is_on_time(base_time + timedelta(minutes=6), scheduled))
        # 6 minutes early (outside window)
        self.assertFalse(is_on_time(base_time - timedelta(minutes=6), scheduled))

    def test_format_timedelta(self):
        td1 = timedelta(days=2, hours=3, minutes=15, seconds=30)
        formatted1 = format_timedelta(td1)
        self.assertIn("2</b> дн.", formatted1)
        self.assertIn("3</b> ч.", formatted1)
        self.assertIn("15</b> мин.", formatted1)
        self.assertIn("30</b> сек.", formatted1)

        td2 = timedelta(minutes=45, seconds=10)
        formatted2 = format_timedelta(td2)
        self.assertNotIn("дн.", formatted2)
        self.assertIn("45</b> мин.", formatted2)

    def _create_mock_init_data(self, user_dict, bot_token=None, tamper=False, auth_date=None):
        token = bot_token or settings.bot_token
        if auth_date is None:
            auth_date = int(datetime.now().timestamp())
        params = {
            "auth_date": str(auth_date),
            "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
            "user": json.dumps(user_dict, separators=(",", ":")),
        }
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
        secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
        calc_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        if tamper:
            calc_hash = "invalid_hash_signature_12345"
        params["hash"] = calc_hash
        return urlencode(params)

    def _auth(self, user_id=None):
        """Заголовки с корректно подписанным initData (по умолчанию тестовый пользователь)"""
        user = {"id": self.user_id if user_id is None else user_id}
        return {"X-Telegram-Init-Data": self._create_mock_init_data(user)}

    def test_validate_telegram_init_data_valid(self):
        user = {"id": 123456, "first_name": "John", "username": "johndoe"}
        init_data = self._create_mock_init_data(user)
        result = validate_telegram_init_data(init_data, settings.bot_token)
        self.assertIsNotNone(result)
        self.assertEqual(result.get("id"), 123456)
        self.assertEqual(result.get("username"), "johndoe")

    def test_validate_telegram_init_data_invalid_hash(self):
        user = {"id": 123456}
        init_data = self._create_mock_init_data(user, tamper=True)
        result = validate_telegram_init_data(init_data, settings.bot_token)
        self.assertIsNone(result)

    def test_validate_telegram_init_data_tampered(self):
        user = {"id": 123456}
        init_data = self._create_mock_init_data(user)
        tampered = init_data.replace("123456", "999999")
        result = validate_telegram_init_data(tampered, settings.bot_token)
        self.assertIsNone(result)

    def test_validate_telegram_init_data_wrong_token(self):
        user = {"id": 123456}
        init_data = self._create_mock_init_data(user, bot_token="12345:wrong_token")
        result = validate_telegram_init_data(init_data, settings.bot_token)
        self.assertIsNone(result)

    def test_validate_telegram_init_data_missing_hash(self):
        result = validate_telegram_init_data("user=%7B%22id%22%3A123%7D&auth_date=12345", settings.bot_token)
        self.assertIsNone(result)

    def test_validate_telegram_init_data_empty(self):
        self.assertIsNone(validate_telegram_init_data("", settings.bot_token))
        self.assertIsNone(validate_telegram_init_data(None, settings.bot_token))
        self.assertIsNone(validate_telegram_init_data("test", ""))

    async def test_stats_with_valid_init_data(self):
        init_data = self._create_mock_init_data({"id": self.user_id})
        headers = {"X-Telegram-Init-Data": init_data}
        resp = await self.client.request("GET", "/api/stats", headers=headers)
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertIn("streak_str", data)
        self.assertIn("calendar_days", data)

    async def test_stats_with_invalid_init_data(self):
        init_data = self._create_mock_init_data({"id": self.user_id}, tamper=True)
        headers = {"X-Telegram-Init-Data": init_data}
        resp = await self.client.request("GET", "/api/stats", headers=headers)
        self.assertEqual(resp.status, 401)
        data = await resp.json()
        self.assertIn("error", data)

    async def test_journal_with_valid_init_data(self):
        with patch("main.bot.send_message", new_callable=AsyncMock):
            init_data = self._create_mock_init_data({"id": self.user_id})
            headers = {"X-Telegram-Init-Data": init_data}
            resp = await self.client.request("POST", "/api/journal", headers=headers, json={
                "content": "A valid authenticated journal reflection note"
            })
            self.assertEqual(resp.status, 200)
            data = await resp.json()
            self.assertTrue(data.get("success"))
            self.assertIn("message", data)

    async def test_journal_with_invalid_init_data(self):
        init_data = self._create_mock_init_data({"id": self.user_id}, tamper=True)
        headers = {"X-Telegram-Init-Data": init_data}
        resp = await self.client.request("POST", "/api/journal", headers=headers, json={
            "content": "A valid journal note with bad auth"
        })
        self.assertEqual(resp.status, 401)

    async def test_relapse_with_invalid_init_data(self):
        init_data = self._create_mock_init_data({"id": self.user_id}, tamper=True)
        headers = {"X-Telegram-Init-Data": init_data}
        resp = await self.client.request("POST", "/api/relapse", headers=headers, json={
            "trigger_reason": "Relapse test"
        })
        self.assertEqual(resp.status, 401)

    async def test_panic_with_invalid_init_data(self):
        init_data = self._create_mock_init_data({"id": self.user_id}, tamper=True)
        headers = {"X-Telegram-Init-Data": init_data}
        resp = await self.client.request("POST", "/api/panic", headers=headers, json={
            "action": "start"
        })
        self.assertEqual(resp.status, 401)

    async def test_spiritual_help_with_valid_init_data(self):
        init_data = self._create_mock_init_data({"id": self.user_id})
        headers = {"X-Telegram-Init-Data": init_data}
        resp = await self.client.request("GET", "/api/spiritual_help?temptation_type=loneliness", headers=headers)
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data.get("ok"))
        self.assertIn("materials", data)

    async def test_every_api_route_requires_signed_init_data(self):
        """Голый user_id в query и теле не дает доступа ни к одному /api/ маршруту"""
        routes = sorted({
            (route.method, route.resource.canonical)
            for route in self.app.router.routes()
            if route.method != "HEAD" and route.resource.canonical.startswith("/api/")
        })
        self.assertGreaterEqual(len(routes), 12)
        payload = {
            "user_id": self.user_id,
            "action": "helped",
            "content": "Чужая запись в дневник",
            "reflection_text": "Притчи 4:23 о том, что сердце нужно хранить с самого начала",
        }
        with patch("main.bot.send_message", new_callable=AsyncMock) as mock_send:
            for method, path in routes:
                with self.subTest(method=method, path=path):
                    resp = await self.client.request(
                        method, path, params={"user_id": str(self.user_id)},
                        json=payload if method == "POST" else None,
                    )
                    self.assertEqual(resp.status, 401)
            await asyncio.sleep(0)
            mock_send.assert_not_called()

        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            self.assertEqual(user.total_relapses, 1)
            entries = (await session.execute(select(JournalEntry))).scalars().all()
            self.assertEqual(entries, [])

    async def test_client_user_id_cannot_override_signed_user(self):
        other_id = 999002
        async with self.session_factory() as session:
            session.add(User(id=other_id, first_name="Other", total_relapses=7))
            await session.commit()

        resp = await self.client.request(
            "GET", "/api/stats", params={"user_id": str(other_id)}, headers=self._auth()
        )
        self.assertEqual(resp.status, 200)
        self.assertEqual((await resp.json())["total_relapses"], 1)

        with patch("main.bot.send_message", new_callable=AsyncMock):
            resp = await self.client.request(
                "POST", "/api/relapse", headers=self._auth(),
                json={"user_id": other_id, "trigger_reason": "Подмена"},
            )
            self.assertEqual(resp.status, 200)

        async with self.session_factory() as session:
            self.assertEqual((await session.get(User, self.user_id)).total_relapses, 2)
            self.assertEqual((await session.get(User, other_id)).total_relapses, 7)

    async def test_init_data_expires_after_24_hours(self):
        now = int(datetime.now().timestamp())
        for age_hours, expected in ((23, 200), (25, 401)):
            with self.subTest(age_hours=age_hours):
                init_data = self._create_mock_init_data(
                    {"id": self.user_id}, auth_date=now - age_hours * 3600
                )
                resp = await self.client.request(
                    "GET", "/api/stats", headers={"X-Telegram-Init-Data": init_data}
                )
                self.assertEqual(resp.status, expected)

    async def test_init_data_accepted_only_from_header(self):
        init_data = self._create_mock_init_data({"id": self.user_id})
        resp = await self.client.request("GET", "/api/stats", params={"initData": init_data})
        self.assertEqual(resp.status, 401)
        resp = await self.client.request("POST", "/api/journal", json={
            "initData": init_data, "content": "Подпись в теле запроса"
        })
        self.assertEqual(resp.status, 401)

    async def test_webapp_hides_directory_listing(self):
        for path in ("/webapp/", "/webapp/js/"):
            with self.subTest(path=path):
                resp = await self.client.request("GET", path)
                self.assertEqual(resp.status, 403)
        resp = await self.client.request("GET", "/webapp/index.html")
        self.assertEqual(resp.status, 200)

    async def test_dashboard_redirect_drops_user_id(self):
        resp = await self.client.request("GET", "/dashboard?user_id=999001", allow_redirects=False)
        self.assertNotIn("user_id", resp.headers.get("Location", ""))

    @patch("database.db_helper.create_async_engine")
    def test_database_helper_postgres_pool_settings(self, mock_create_engine):
        helper = DatabaseHelper("postgresql+asyncpg://user:pass@localhost/testdb")
        mock_create_engine.assert_called_once()
        _, kwargs = mock_create_engine.call_args
        self.assertTrue(kwargs.get("pool_pre_ping"))
        self.assertEqual(kwargs.get("pool_recycle"), 180)
        self.assertEqual(kwargs.get("connect_args", {}).get("statement_cache_size"), 0)

    @patch("database.db_helper.create_async_engine")
    def test_database_helper_sqlite_pool_settings(self, mock_create_engine):
        helper = DatabaseHelper("sqlite+aiosqlite:///:memory:")
        mock_create_engine.assert_called_once()
        _, kwargs = mock_create_engine.call_args
        self.assertNotIn("pool_pre_ping", kwargs)
        self.assertNotIn("pool_recycle", kwargs)
        self.assertEqual(kwargs.get("connect_args", {}).get("check_same_thread"), False)

    def test_scheduler_not_started_when_bot_paused(self):
        from services import scheduler as sched_mod
        with patch.object(settings, "bot_paused", True), \
             patch.object(sched_mod.scheduler, "start") as mock_start, \
             patch.object(sched_mod.scheduler, "add_job") as mock_add_job:
            sched_mod.setup_scheduler()
            mock_start.assert_not_called()
            mock_add_job.assert_not_called()

    async def test_missed_deadlines_skips_inactive_user(self):
        from services.scheduler import check_missed_deadlines
        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            user.is_active = False
            session.add(CheckInLog(
                user_id=self.user_id,
                checkin_date=date.today() - timedelta(days=2),
                status="pending"
            ))
            await session.commit()

        with patch("main.bot.send_message", new_callable=AsyncMock) as mock_send:
            await check_missed_deadlines()
            mock_send.assert_not_called()

        async with self.session_factory() as session:
            logs = (await session.execute(select(CheckInLog).where(CheckInLog.user_id == self.user_id))).scalars().all()
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0].status, "pending")

    async def test_unanswered_day_becomes_missed_after_24h(self):
        from services.scheduler import check_missed_deadlines
        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            user.is_active = True
            user.consecutive_missed_checkins = 0
            user.last_checkin_message_id = 777
            session.add(CheckInLog(
                user_id=self.user_id,
                checkin_date=date.today() - timedelta(days=2),
                status="pending",
                message_id=777
            ))
            await session.commit()

        with patch("main.bot.delete_message", new_callable=AsyncMock) as mock_del, \
             patch("main.bot.send_message", new_callable=AsyncMock) as mock_send:
            await check_missed_deadlines()
            mock_del.assert_awaited_once_with(chat_id=self.user_id, message_id=777)
            mock_send.assert_not_called()

        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            self.assertEqual(user.consecutive_missed_checkins, 1)
            self.assertTrue(user.is_active)
            self.assertIsNone(user.last_checkin_message_id)
            log = (await session.execute(select(CheckInLog).where(CheckInLog.user_id == self.user_id))).scalar_one()
            self.assertEqual(log.status, "missed")
            self.assertIsNone(log.excuse_reason)

    async def test_auto_pause_after_7_consecutive_missed_days(self):
        from services.scheduler import check_missed_deadlines
        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            user.is_active = True
            user.consecutive_missed_checkins = 6
            session.add(CheckInLog(
                user_id=self.user_id,
                checkin_date=date.today() - timedelta(days=2),
                status="pending",
                message_id=888
            ))
            await session.commit()

        with patch("main.bot.delete_message", new_callable=AsyncMock), \
             patch("main.bot.send_message", new_callable=AsyncMock) as mock_send, \
             patch("services.userbot_client.userbot.send_message_to_partner", new_callable=AsyncMock) as mock_partner:
            await check_missed_deadlines()
            mock_partner.assert_not_called()
            mock_send.assert_awaited_once()
            args, kwargs = mock_send.call_args
            self.assertEqual(kwargs.get("chat_id"), self.user_id)
            self.assertIn("паузу", kwargs.get("text", ""))

        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            self.assertEqual(user.consecutive_missed_checkins, 7)
            self.assertFalse(user.is_active)

    async def test_apply_nov_2026_fresh_start_reset_is_idempotent(self):
        from database.models import SystemMigration
        target_id = 5037862619
        async with self.session_factory() as session:
            session.add(User(
                id=target_id,
                username="misha",
                first_name="Michael",
                timezone="Europe/Kyiv",
                partner_username="8215716011",
                total_relapses=33,
                forgot_count=3,
                consecutive_missed_checkins=5,
                awarded_milestones="1,3,7,14,30",
                is_active=False
            ))
            session.add(RelapseLog(user_id=target_id, trigger_reason="Old trigger"))
            session.add(SlipEvent(user_id=target_id, notified_partner=True))
            session.add(CheckInLog(user_id=target_id, checkin_date=date(2026, 11, 17), status="missed"))
            session.add(JournalEntry(user_id=target_id, entry_date=date(2026, 11, 1), content="Old journal"))
            await session.commit()

        applied1 = await db_helper.apply_nov_2026_fresh_start_reset(target_user_id=target_id)
        self.assertTrue(applied1)

        async with self.session_factory() as session:
            user = await session.get(User, target_id)
            self.assertTrue(user.is_active)
            self.assertEqual(user.total_relapses, 1)
            self.assertEqual(user.forgot_count, 0)
            self.assertEqual(user.consecutive_missed_checkins, 0)
            self.assertEqual(user.awarded_milestones, "1,3")
            self.assertEqual(user.streak_start, datetime(2026, 11, 19, 20, 0, 0))
            self.assertEqual(user.partner_username, "8215716011")

            relapses = (await session.execute(select(RelapseLog).where(RelapseLog.user_id == target_id))).scalars().all()
            slips = (await session.execute(select(SlipEvent).where(SlipEvent.user_id == target_id))).scalars().all()
            checkins = (await session.execute(select(CheckInLog).where(CheckInLog.user_id == target_id).order_by(CheckInLog.checkin_date))).scalars().all()
            journals = (await session.execute(select(JournalEntry).where(JournalEntry.user_id == target_id))).scalars().all()

            self.assertEqual(len(relapses), 1)
            self.assertEqual(relapses[0].timestamp, datetime(2026, 11, 19, 20, 0, 0))
            self.assertEqual(len(slips), 1)
            self.assertTrue(slips[0].notified_partner)
            self.assertEqual([(c.checkin_date, c.status) for c in checkins], [
                (date(2026, 11, 19), "relapsed"),
                (date(2026, 11, 20), "clean"),
                (date(2026, 11, 21), "clean"),
                (date(2026, 11, 22), "clean"),
            ])
            self.assertEqual(len(journals), 0)

            # Second run must be idempotent no-op
            session.add(JournalEntry(user_id=target_id, entry_date=date(2026, 11, 23), content="New note after reset"))
            await session.commit()

        applied2 = await db_helper.apply_nov_2026_fresh_start_reset(target_user_id=target_id)
        self.assertFalse(applied2)

        async with self.session_factory() as session:
            journals_after = (await session.execute(select(JournalEntry).where(JournalEntry.user_id == target_id))).scalars().all()
            self.assertEqual(len(journals_after), 1)

    async def test_checkin_clean_anytime_resets_missed_counter(self):
        from handlers.checkin import process_checkin_clean
        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            user.consecutive_missed_checkins = 4
            user.checkin_time = "03:00"
            session.add(CheckInLog(
                user_id=self.user_id,
                checkin_date=date.today(),
                status="pending"
            ))
            await session.commit()

        mock_callback = MagicMock()
        mock_callback.from_user.id = self.user_id
        mock_callback.message.edit_text = AsyncMock()
        mock_callback.message.answer = AsyncMock()
        mock_callback.answer = AsyncMock()

        with patch("services.ai_service.ai_service.generate_clean_checkin_response", new_callable=AsyncMock, return_value="Молодец!"):
            await process_checkin_clean(mock_callback)

        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            self.assertEqual(user.consecutive_missed_checkins, 0)
            log = (await session.execute(select(CheckInLog).where(CheckInLog.user_id == self.user_id))).scalar_one()
            self.assertEqual(log.status, "clean")
            self.assertIsNone(log.excuse_reason)

    async def test_resume_from_pause_callbacks(self):
        from handlers.common import process_resume_from_pause
        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            user.is_active = False
            user.consecutive_missed_checkins = 7
            await session.commit()

        cb = MagicMock()
        cb.from_user.id = self.user_id
        cb.message.edit_text = AsyncMock()
        cb.answer = AsyncMock()

        cb.message.answer = AsyncMock()
        await process_resume_from_pause(cb)
        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            self.assertTrue(user.is_active)
            self.assertEqual(user.consecutive_missed_checkins, 0)
            cb.message.edit_text.assert_awaited()

    async def test_check_and_send_checkins_drift_tolerant(self):
        import pytz
        from services.scheduler import check_and_send_checkins

        kyiv_tz = pytz.timezone("Europe/Kyiv")
        fake_now_kyiv = kyiv_tz.localize(datetime(2026, 11, 23, 21, 1, 10))  # 21:01 (drifted 1 min past 21:00)

        mock_sent = MagicMock()
        mock_sent.message_id = 555

        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            user.is_active = True
            user.checkin_time = "21:00"
            user.timezone = "Europe/Kyiv"
            await session.commit()

        with patch("services.scheduler.datetime") as mock_dt, \
             patch("main.bot.send_message", new_callable=AsyncMock, return_value=mock_sent) as mock_send:
            mock_dt.now.side_effect = lambda tz=None: fake_now_kyiv if tz else datetime(2026, 11, 23, 21, 1, 10)
            mock_dt.combine = datetime.combine

            # First tick at 21:01 sends even though scheduled was 21:00
            await check_and_send_checkins()
            self.assertEqual(mock_send.call_count, 1)

            # Second tick at 21:02 must NOT send duplicate
            await check_and_send_checkins()
            self.assertEqual(mock_send.call_count, 1)

        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            self.assertEqual(user.last_checkin_message_id, 555)
            log = (await session.execute(select(CheckInLog).where(CheckInLog.user_id == self.user_id))).scalar_one()
            self.assertEqual(log.checkin_date, date(2026, 11, 23))
            self.assertEqual(log.message_id, 555)

    async def test_apply_nov_2026_24_relapse_record_is_idempotent(self):
        target_id = 5037862619
        async with self.session_factory() as session:
            session.add(User(
                id=target_id,
                username="misha",
                first_name="Michael",
                timezone="Europe/Kyiv",
                streak_start=datetime(2026, 11, 19, 20, 0, 0),
                total_relapses=1,
                is_active=True
            ))
            session.add(RelapseLog(
                user_id=target_id,
                timestamp=datetime(2026, 11, 19, 20, 0, 0),
                trigger_reason="Срыв (четверг, 19.11.2026)"
            ))
            session.add(CheckInLog(
                user_id=target_id,
                checkin_date=date(2026, 11, 24),
                status="clean",
                excuse_reason="Авто-отметка (>24ч без ответа)"
            ))
            await session.commit()

        applied1 = await db_helper.apply_nov_2026_24_relapse_record(target_user_id=target_id)
        self.assertTrue(applied1)

        async with self.session_factory() as session:
            user = await session.get(User, target_id)
            self.assertEqual(user.total_relapses, 2)
            self.assertEqual(user.streak_start, datetime(2026, 11, 24, 21, 0, 0))
            relapses = (await session.execute(select(RelapseLog).where(RelapseLog.user_id == target_id).order_by(RelapseLog.timestamp))).scalars().all()
            self.assertEqual(len(relapses), 2)
            self.assertEqual(relapses[-1].trigger_reason, "Искушение в интернете")
            ch = (await session.execute(select(CheckInLog).where(and_(CheckInLog.user_id == target_id, CheckInLog.checkin_date == date(2026, 11, 24))))).scalar_one()
            self.assertEqual(ch.status, "relapsed")
            self.assertIsNone(ch.excuse_reason)
            slips = (await session.execute(select(SlipEvent).where(SlipEvent.user_id == target_id))).scalars().all()
            self.assertEqual(len(slips), 1)
            self.assertFalse(slips[0].notified_partner)

        applied2 = await db_helper.apply_nov_2026_24_relapse_record(target_user_id=target_id)
        self.assertFalse(applied2)

    async def test_transfer_user_account_moves_all_data_and_is_idempotent(self):
        from database.models import RecoveryTask, UserPlan
        old_id = 5037862619
        new_id = 8215716011
        now_dt = datetime(2026, 11, 25, 20, 53, 0)

        async with self.session_factory() as session:
            session.add(User(
                id=old_id,
                username="old_acc",
                first_name="Michael",
                timezone="Europe/Kyiv",
                streak_start=now_dt,
                total_relapses=1,
                awarded_milestones="1,3",
                is_active=True
            ))
            session.add(User(
                id=new_id,
                username="new_acc",
                first_name="Michael New",
                timezone="Europe/Kyiv",
                total_relapses=0,
                is_active=True
            ))
            session.add(RelapseLog(user_id=old_id, timestamp=now_dt, trigger_reason="Искушение в интернете"))
            session.add(CheckInLog(user_id=old_id, checkin_date=date(2026, 11, 25), status="relapsed", timestamp=now_dt))
            session.add(CheckInLog(user_id=new_id, checkin_date=date(2026, 11, 25), status="pending"))
            session.add(JournalEntry(user_id=old_id, entry_date=date(2026, 11, 25), content="Важная заметка"))
            session.add(SlipEvent(user_id=old_id, occurred_at=now_dt, notified_partner=False))
            session.add(RecoveryTask(
                user_id=old_id,
                created_at=now_dt,
                due_at=now_dt + timedelta(hours=24),
                article_url="https://wol.jw.org/ru/wol/d/r2/lp-u/1102021240",
                article_title="Бог хочет, чтобы мы были чистыми",
                status="open"
            ))
            session.add(UserPlan(user_id=old_id, kind="reason", text="Чистая совесть"))
            await session.commit()

        moved1 = await db_helper.transfer_user_account(old_id, new_id)
        self.assertTrue(moved1)

        async with self.session_factory() as session:
            old_u = await session.get(User, old_id)
            new_u = await session.get(User, new_id)
            self.assertFalse(old_u.is_active)
            self.assertTrue(new_u.is_active)
            self.assertEqual(new_u.username, "new_acc")
            self.assertEqual(new_u.streak_start, now_dt)
            self.assertEqual(new_u.total_relapses, 1)
            self.assertEqual(new_u.awarded_milestones, "1,3")

            for model in (RelapseLog, CheckInLog, JournalEntry, SlipEvent, RecoveryTask, UserPlan):
                old_rows = (await session.execute(select(model).where(model.user_id == old_id))).scalars().all()
                new_rows = (await session.execute(select(model).where(model.user_id == new_id))).scalars().all()
                self.assertEqual(len(old_rows), 0)
                self.assertEqual(len(new_rows), 1)

        moved2 = await db_helper.transfer_user_account(old_id, new_id)
        self.assertFalse(moved2)

if __name__ == "__main__":
    unittest.main()
