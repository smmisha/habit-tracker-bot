import json
import re
import sys
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Chat, Message
from aiogram.types import User as TgUser
from aiohttp.test_utils import AioHTTPTestCase
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config.config import settings
from database.db_helper import db_helper
from database.models import Base, User, UserPlan
from handlers import common
from main import create_web_app
from services.app_auth import APP_TOKEN_MAX_AGE_SECONDS, generate_app_token, validate_app_token
from utils.states import Form


class _RecordingSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent = []

    async def make_request(self, bot, method, timeout=None):
        self.sent.append(method)
        return True

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        if False:
            yield b""

    async def close(self):
        return None


class TestPurePathToken(unittest.TestCase):
    def test_generate_and_validate_token(self):
        now = 1_800_000_000
        token = generate_app_token(123456, "bot-secret-token", issued_at=now)
        self.assertEqual(validate_app_token(token, "bot-secret-token", now=now + 10), 123456)

    def test_rejects_tampered_or_expired_tokens(self):
        now = 1_800_000_000
        token = generate_app_token(123456, "bot-secret-token", issued_at=now)
        parts = token.split(".")
        tampered_user = f"{parts[0]}.999999.{parts[2]}.{parts[3]}"
        tampered_sig = f"{parts[0]}.{parts[1]}.{parts[2]}.{'0' * 32}"

        self.assertIsNone(validate_app_token(tampered_user, "bot-secret-token", now=now))
        self.assertIsNone(validate_app_token(tampered_sig, "bot-secret-token", now=now))
        self.assertIsNone(validate_app_token(token, "wrong-bot-token", now=now))
        self.assertIsNone(
            validate_app_token(token, "bot-secret-token", now=now + APP_TOKEN_MAX_AGE_SECONDS + 1)
        )
        self.assertIsNone(validate_app_token(token, "bot-secret-token", now=now - 120))


class TestPurePathApi(AioHTTPTestCase):
    async def setUpAsync(self):
        await super().setUpAsync()
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        self.session_factory = async_sessionmaker(
            bind=self.engine, class_=AsyncSession, expire_on_commit=False
        )
        self.orig_engine = db_helper.engine
        self.orig_factory = db_helper.session_factory
        db_helper.engine = self.engine
        db_helper.session_factory = self.session_factory

        self.user_id = 777001
        async with self.session_factory() as session:
            session.add(
                User(
                    id=self.user_id,
                    username="purepath_user",
                    first_name="PurePath",
                    streak_start=datetime.now() - timedelta(days=3),
                    consecutive_missed_checkins=2,
                )
            )
            session.add(UserPlan(user_id=self.user_id, kind="if_then", text="Если тянет в ленту, убираю телефон"))
            session.add(UserPlan(user_id=self.user_id, kind="reason", text="Чистая совесть перед Иеговой"))
            await session.commit()

        self.app_token = generate_app_token(self.user_id, settings.bot_token, issued_at=int(time.time()))

    async def tearDownAsync(self):
        db_helper.engine = self.orig_engine
        db_helper.session_factory = self.orig_factory
        await self.engine.dispose()
        await super().tearDownAsync()

    async def get_application(self):
        return create_web_app()

    async def test_stats_accepts_x_app_token_and_bearer(self):
        resp = await self.client.request("GET", "/api/stats", headers={"X-App-Token": self.app_token})
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertIn("streak_str", data)

        resp_bearer = await self.client.request(
            "GET", "/api/stats", headers={"Authorization": f"Bearer {self.app_token}"}
        )
        self.assertEqual(resp_bearer.status, 200)

        resp_bad = await self.client.request("GET", "/api/stats", headers={"X-App-Token": "pp1.1.1.deadbeef"})
        self.assertEqual(resp_bad.status, 401)

    async def test_intercept_choice_requires_auth_and_returns_plans(self):
        unauth = await self.client.request(
            "POST", "/api/intercept_choice", json={"choice": "god", "source_app": "TikTok"}
        )
        self.assertEqual(unauth.status, 401)

        bad = await self.client.request(
            "POST",
            "/api/intercept_choice",
            headers={"X-App-Token": self.app_token},
            json={"choice": "invalid"},
        )
        self.assertEqual(bad.status, 400)

        resp = await self.client.request(
            "POST",
            "/api/intercept_choice",
            headers={"X-App-Token": self.app_token},
            json={"choice": "god", "source_app": "TikTok"},
        )
        self.assertEqual(resp.status, 200)
        payload = await resp.json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["choice"], "god")
        self.assertEqual(len(payload["plans"]["if_then"]), 1)
        self.assertEqual(len(payload["plans"]["reason"]), 1)

        async with self.session_factory() as session:
            user = await session.get(User, self.user_id)
            self.assertEqual(user.consecutive_missed_checkins, 0)


class TestAppCommand(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.session_factory = async_sessionmaker(bind=self.engine, class_=AsyncSession, expire_on_commit=False)
        self.originals = (db_helper.engine, db_helper.session_factory)
        db_helper.engine, db_helper.session_factory = self.engine, self.session_factory

        self.storage = MemoryStorage()
        self.session = _RecordingSession()
        self.bot = Bot(
            "123456:TEST-FAKE-TOKEN-FOR-LOCAL-TESTS",
            session=self.session,
            default=DefaultBotProperties(parse_mode="HTML"),
        )

    async def asyncTearDown(self):
        db_helper.engine, db_helper.session_factory = self.originals
        await self.engine.dispose()

    async def test_app_command_issues_valid_token_and_clears_fsm(self):
        user_id = 555001
        async with self.session_factory() as session:
            session.add(User(id=user_id, first_name="Micha"))
            await session.commit()

        state = FSMContext(
            storage=self.storage,
            key=StorageKey(bot_id=self.bot.id, chat_id=user_id, user_id=user_id),
        )
        await state.set_state(Form.waiting_for_relapse_trigger_other)

        msg = Message(
            message_id=10,
            date=datetime.now(),
            chat=Chat(id=user_id, type="private"),
            from_user=TgUser(id=user_id, is_bot=False, first_name="Micha"),
            text="/app",
        ).as_(self.bot)
        await common.cmd_app_connect(msg, state)

        self.assertIsNone(await state.get_state())
        text = "\n".join(getattr(m, "text", "") or "" for m in self.session.sent)
        self.assertIn("purepath://intercept", text)
        match = re.search(r"pp1\.\d+\.\d+\.[0-9a-f]{32}", text)
        self.assertIsNotNone(match)
        self.assertEqual(validate_app_token(match.group(0), settings.bot_token), user_id)

    async def test_app_command_requires_existing_user(self):
        state = FSMContext(
            storage=self.storage,
            key=StorageKey(bot_id=self.bot.id, chat_id=888001, user_id=888001),
        )
        msg = Message(
            message_id=11,
            date=datetime.now(),
            chat=Chat(id=888001, type="private"),
            from_user=TgUser(id=888001, is_bot=False, first_name="New"),
            text="/app",
        ).as_(self.bot)
        await common.cmd_app_connect(msg, state)
        text = "\n".join(getattr(m, "text", "") or "" for m in self.session.sent)
        self.assertIn("/start", text)


class TestSafariContentBlockerRules(unittest.TestCase):
    def test_safari_content_blocker_rules_valid_and_targeted(self):
        blocker_path = Path(__file__).parent.parent / "ios" / "PurePathBlocker" / "blockerList.json"
        rules = json.loads(blocker_path.read_text(encoding="utf-8"))
        self.assertIsInstance(rules, list)
        self.assertGreaterEqual(len(rules), 5)

        patterns = []
        for idx, rule in enumerate(rules):
            pat = rule["trigger"]["url-filter"]
            pat.encode("ascii")
            for pos, ch in enumerate(pat[:-1]):
                self.assertFalse(
                    ch == "$" and (pos == 0 or pat[pos - 1] != "\\"),
                    f"Rule {idx} has non-trailing $ anchor",
                )
            self.assertEqual(rule["action"]["type"], "block")
            patterns.append(re.compile(pat, re.IGNORECASE))

        blocked_urls = [
            "https://www.pornhub.com/view_video.php?viewkey=123",
            "https://xvideos.com/",
            "https://www.reddit.com/r/nsfw",
            "https://www.reddit.com/r/gonewild/top/?t=week",
            "https://www.google.com/search?q=porn+video",
            "https://x.com/search?q=nsfw",
        ]
        allowed_urls = [
            "https://wol.jw.org/ru/wol/d/r2/lp-u/2019447",
            "https://www.jw.org/ru/",
            "https://t.me/XXXhabitTracker_bot",
            "https://github.com/smmisha",
            "https://www.google.com/search?q=swiftui+wkwebview",
        ]

        for url in blocked_urls:
            self.assertTrue(any(p.search(url) for p in patterns), f"Expected blocked: {url}")
        for url in allowed_urls:
            self.assertFalse(any(p.search(url) for p in patterns), f"Expected allowed: {url}")
