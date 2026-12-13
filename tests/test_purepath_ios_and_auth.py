import json
import plistlib
import re
import sys
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config.config import settings
from database.db_helper import db_helper
from database.models import Base, IdleTimeLog, JournalEntry, User, UserPlan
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
        from main import _INTERCEPT_PASSES

        _INTERCEPT_PASSES.clear()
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

    async def test_dns_family_mobileconfig_is_valid_apple_plist(self):
        for route in ("/dns/cloudflare-family.mobileconfig", "/dns/adguard-family.mobileconfig"):
            resp = await self.client.request("GET", route)
            self.assertEqual(resp.status, 200)
            self.assertIn("application/x-apple-aspen-config", resp.headers.get("Content-Type", ""))
            raw = await resp.read()
            plist = plistlib.loads(raw)
            self.assertEqual(plist["PayloadType"], "Configuration")
            dns_payload = plist["PayloadContent"][0]
            self.assertEqual(dns_payload["PayloadType"], "com.apple.dnsSettings.managed")
            self.assertEqual(dns_payload["DNSSettings"]["DNSProtocol"], "HTTPS")
            self.assertEqual(
                dns_payload["DNSSettings"]["ServerURL"],
                "https://family.cloudflare-dns.com/dns-query",
            )
            self.assertEqual(
                dns_payload["DNSSettings"]["ServerAddresses"],
                ["1.1.1.3", "1.0.0.3"],
            )

    async def test_webapp_has_collapsible_dns_installed_toggle(self):
        resp_html = await self.client.request("GET", "/webapp/index.html")
        self.assertEqual(resp_html.status, 200)
        html = await resp_html.text()
        self.assertIn('id="shortcuts-setup-card"', html)
        self.assertIn('id="btn-shortcuts-mark-installed"', html)
        self.assertIn('id="shortcuts-installed-card"', html)
        self.assertIn('id="btn-shortcuts-reopen"', html)
        self.assertIn('id="dns-filter-setup"', html)
        self.assertIn('id="btn-dns-mark-installed"', html)
        self.assertIn('id="dns-filter-installed"', html)
        self.assertIn('id="btn-dns-reopen"', html)

        resp_js = await self.client.request("GET", "/webapp/js/app.js")
        self.assertEqual(resp_js.status, 200)
        js = await resp_js.text()
        self.assertIn("initCollapsibleSetupCard", js)
        self.assertIn("initShortcutsSetupCard", js)
        self.assertIn("initDnsFilterCard", js)
        self.assertIn("validatePurposeReasonClient", js)
        self.assertIn("renderDailyVerseUI", js)
        self.assertIn("markDailyVerseRead", js)
        self.assertIn("isWorkPassApp", js)
        self.assertIn("WORK_PASS_APPS", js)
        self.assertIn("sendInterceptChoice('work')", js)
        self.assertIn("sendInterceptChoice('idle'", js)
        self.assertIn("renderIdleStats", js)
        self.assertIn("finishActiveIdleSession", js)
        self.assertIn("IDLE_PAUSE_SECONDS", js)
        self.assertIn("resetIdleWaitState", js)
        self.assertIn("consumeUrlToken", js)
        self.assertIn("registerServiceWorker", js)
        self.assertIn("saveOfflineSnapshot", js)
        self.assertIn("renderOfflineSosSteps", js)
        self.assertIn("copyOfflineEmergencyNote", js)

        self.assertIn('id="btn-intercept-purpose"', html)
        self.assertIn('id="btn-intercept-work"', html)
        self.assertIn('id="btn-intercept-idle"', html)
        self.assertIn('id="intercept-idle-panel"', html)
        self.assertIn('data-idle-minutes="8"', html)
        self.assertIn('data-idle-minutes="12"', html)
        self.assertNotIn('data-idle-minutes="10"', html)
        self.assertNotIn('data-idle-minutes="15"', html)
        self.assertNotIn('data-idle-minutes="30"', html)
        self.assertNotIn('data-idle-minutes="60"', html)
        self.assertIn('id="intercept-idle-wait"', html)
        self.assertIn('id="intercept-idle-wait-quote"', html)
        self.assertIn('id="btn-intercept-idle-confirm"', html)
        self.assertIn('id="btn-intercept-idle-finish"', html)
        self.assertIn('id="idle-time-section"', html)
        self.assertIn('id="idle-week-quote"', html)
        self.assertIn('id="intercept-granted-title"', html)
        self.assertIn('id="intercept-purpose-panel"', html)
        self.assertIn('id="intercept-purpose-input"', html)
        self.assertIn('id="btn-intercept-purpose-submit"', html)
        self.assertIn('id="intercept-satan-confirm"', html)
        self.assertIn('id="btn-intercept-satan-misclick"', html)
        self.assertIn('id="btn-intercept-satan-proceed"', html)
        self.assertIn('id="intercept-purpose-app-picker"', html)
        self.assertIn('id="intercept-verse-gate"', html)
        self.assertIn('id="btn-intercept-open-jwlibrary"', html)
        self.assertIn('id="btn-intercept-mark-verse-read"', html)
        self.assertIn('id="daily-verse-dashboard-card"', html)
        self.assertIn('/shortcut/purepath.shortcut', html)
        self.assertIn('/shortcut/purepath-timer.shortcut', html)
        self.assertIn('/shortcut/purepath-web.shortcut', html)
        self.assertIn('/shortcut/purepath-web-timer.shortcut', html)
        self.assertIn('/webapp/manifest.webmanifest', html)
        self.assertIn('apple-mobile-web-app-capable', html)
        self.assertIn('id="offline-status-banner"', html)
        self.assertIn('id="web-backup-container"', html)
        self.assertIn('id="btn-copy-offline-note"', html)

        main_block = html.split('id="intercept-main-actions"', 1)[1].split("</div>", 1)[0]
        self.assertIn("Я поклоняюсь Иегове", main_block)
        self.assertIn('id="btn-intercept-satan"', main_block)
        self.assertNotIn('id="btn-intercept-purpose"', main_block)

        god_block = html.split('id="intercept-god-result"', 1)[1].split('id="intercept-satan-confirm"', 1)[0]
        self.assertIn('id="btn-intercept-purpose"', god_block)

    async def test_signed_purepath_shortcut_served_with_aea1_header(self):
        for endpoint, fname in [
            ("/shortcut/purepath.shortcut", "PurePath.shortcut"),
            ("/shortcut/purepath-timer.shortcut", "PurePathTimer.shortcut"),
            ("/shortcut/purepath-web.shortcut", "PurePathWeb.shortcut"),
            ("/shortcut/purepath-web-timer.shortcut", "PurePathWebTimer.shortcut"),
        ]:
            resp = await self.client.request("GET", endpoint)
            self.assertEqual(resp.status, 200)
            self.assertIn("application/x-apple-shortcut", resp.headers.get("Content-Type", ""))
            self.assertIn(fname, resp.headers.get("Content-Disposition", ""))
            raw = await resp.read()
            self.assertTrue(raw.startswith(b"AEA1"))
            self.assertGreater(len(raw), 5000)

    async def test_pwa_manifest_icons_and_service_worker_served(self):
        resp_manifest = await self.client.request("GET", "/webapp/manifest.webmanifest")
        self.assertEqual(resp_manifest.status, 200)
        self.assertIn("application/manifest+json", resp_manifest.headers.get("Content-Type", ""))
        manifest = json.loads(await resp_manifest.text())
        self.assertEqual(manifest["name"], "PurePath")
        self.assertEqual(manifest["display"], "standalone")
        self.assertTrue(len(manifest["icons"]) >= 2)
        for icon in manifest["icons"]:
            icon_resp = await self.client.request("GET", icon["src"])
            self.assertEqual(icon_resp.status, 200)
            self.assertTrue((await icon_resp.read()).startswith(b"\x89PNG"))

        touch_resp = await self.client.request("GET", "/webapp/icons/apple-touch-icon.png")
        self.assertEqual(touch_resp.status, 200)
        self.assertTrue((await touch_resp.read()).startswith(b"\x89PNG"))

        sw_resp = await self.client.request("GET", "/webapp/sw.js")
        self.assertEqual(sw_resp.status, 200)
        self.assertIn("javascript", sw_resp.headers.get("Content-Type", ""))
        sw_text = await sw_resp.text()
        self.assertIn("purepath-offline-", sw_text)
        self.assertIn("/webapp/index.html", sw_text)

    async def test_resolve_app_launch_url_handles_app_store_and_exact_x(self):
        from main import _resolve_app_launch_url, _resolve_app_native_url

        self.assertEqual(_resolve_app_launch_url("App Store"), "https://apps.apple.com/")
        self.assertEqual(_resolve_app_launch_url("Discord"), "https://discord.com/app")
        self.assertEqual(_resolve_app_launch_url("Telegram"), "tg://resolve")
        self.assertEqual(_resolve_app_launch_url("X"), "https://x.com/")
        self.assertIsNone(_resolve_app_launch_url("Firefox"))

        self.assertEqual(_resolve_app_native_url("TikTok"), "snssdk1233://")
        self.assertEqual(_resolve_app_native_url("Discord"), "discord://")
        self.assertEqual(_resolve_app_native_url("Instagram"), "instagram://app")
        self.assertEqual(_resolve_app_native_url("App Store"), "itms-apps://itunes.apple.com/")
        self.assertIsNone(_resolve_app_native_url("Firefox"))

        ios_root = Path(__file__).parent.parent / "ios" / "PurePath"
        info_plist = plistlib.loads((ios_root / "Info.plist").read_bytes())
        queries = set(info_plist["LSApplicationQueriesSchemes"])
        for expected in ("tg", "snssdk1233", "instagram", "youtube", "twitter", "barcelona", "duckduckgo", "itms-apps"):
            self.assertIn(expected, queries)
        webview_src = (ios_root / "WebViewContainer.swift").read_text(encoding="utf-8")
        self.assertIn('case "openApp":', webview_src)
        self.assertIn("__PUREPATH_NATIVE_BUILD__ = 2", webview_src)

    async def test_intercept_purpose_requires_reason_logs_journal_and_grants_pass(self):
        # Нельзя получить пропуск без авторизации
        unauth_pass = await self.client.request("GET", "/api/intercept_pass?app=Instagram")
        self.assertEqual(unauth_pass.status, 401)

        # Короткая или ленивая отписка отклоняется
        for bad_reason in ["", "привет", "просто", "ааааааааааааа", "просто посмотреть"]:
            bad_resp = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "purpose", "source_app": "Instagram", "reason": bad_reason},
            )
            self.assertEqual(bad_resp.status, 400, f"Expected 400 for reason={bad_reason!r}")

        # До подтверждения причины пропуск неактивен (и отдаёт no-store + fmt=text)
        before_pass = await self.client.request(
            "GET",
            f"/api/intercept_pass?app=Instagram&token={self.app_token}",
        )
        self.assertEqual(before_pass.status, 200)
        self.assertIn("no-store", before_pass.headers.get("Cache-Control", ""))
        self.assertFalse((await before_pass.json())["allow"])

        before_text = await self.client.request(
            "GET",
            f"/api/intercept_pass?fmt=text&token={self.app_token}",
        )
        self.assertEqual(before_text.status, 200)
        self.assertIn("no-store", before_text.headers.get("Cache-Control", ""))
        self.assertEqual(await before_text.text(), "BLOCK")

        # Пока ежедневный стих не отмечен — вход по делу заблокирован (403)
        valid_reason = "Ответить клиенту по заказу и сразу закрыть"
        locked_resp = await self.client.request(
            "POST",
            "/api/intercept_choice",
            headers={"X-App-Token": self.app_token},
            json={"choice": "purpose", "source_app": "Instagram", "reason": valid_reason},
        )
        self.assertEqual(locked_resp.status, 403)
        locked_data = await locked_resp.json()
        self.assertTrue(locked_data["verse_required"])
        self.assertFalse(locked_data["daily_verse"]["read"])
        self.assertTrue(
            locked_data["daily_verse"]["jw_library_url"].startswith(
                "https://www.jw.org/finder?wtlocale=U&alias=daily-text&date="
            )
        )

        # Отмечаем чтение ежедневного стиха — после этого вход по делу открывается
        verse_resp = await self.client.request(
            "POST",
            "/api/daily_verse/read",
            headers={"X-App-Token": self.app_token},
            json={},
        )
        self.assertEqual(verse_resp.status, 200)
        verse_payload = await verse_resp.json()
        self.assertTrue(verse_payload["daily_verse"]["read"])

        # Конкретная причина сохраняется в дневник и открывает 5-минутный пропуск
        ok_resp = await self.client.request(
            "POST",
            "/api/intercept_choice",
            headers={"X-App-Token": self.app_token},
            json={"choice": "purpose", "source_app": "Instagram", "reason": valid_reason},
        )
        self.assertEqual(ok_resp.status, 200)
        payload = await ok_resp.json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["choice"], "purpose")
        self.assertEqual(payload["allow_seconds"], 300)
        self.assertEqual(payload["launch_url"], "https://www.instagram.com/")

        after_pass = await self.client.request(
            "GET",
            f"/api/intercept_pass?app=Instagram&token={self.app_token}",
        )
        self.assertEqual(after_pass.status, 200)
        pass_data = await after_pass.json()
        self.assertTrue(pass_data["allow"])
        self.assertGreater(pass_data["remaining_seconds"], 0)

        after_text = await self.client.request(
            "POST",
            f"/api/intercept_pass?fmt=text&token={self.app_token}",
        )
        self.assertEqual(after_text.status, 200)
        self.assertIn("no-store", after_text.headers.get("Cache-Control", ""))
        self.assertEqual(await after_text.text(), "ALLOW")

        async with self.session_factory() as session:
            entries = (
                await session.execute(select(JournalEntry).where(JournalEntry.user_id == self.user_id))
            ).scalars().all()
            self.assertEqual(len(entries), 1)
            self.assertIn(valid_reason, entries[0].content)
            self.assertIn("Instagram", entries[0].content)

        # Второй вход по делу в тот же день + обычная заметка в Дневник не перезаписывают и не ломают друг друга
        ok_resp2 = await self.client.request(
            "POST",
            "/api/intercept_choice",
            headers={"X-App-Token": self.app_token},
            json={"choice": "purpose", "source_app": "Telegram", "reason": "Проверить сообщение от брата по служению"},
        )
        self.assertEqual(ok_resp2.status, 200)

        journal_resp = await self.client.request(
            "POST",
            "/api/journal",
            headers={"X-App-Token": self.app_token},
            json={"content": "Обычная дневная заметка о своём состоянии и молитве"},
        )
        self.assertEqual(journal_resp.status, 200)

        stats_resp = await self.client.request("GET", "/api/stats", headers={"X-App-Token": self.app_token})
        self.assertEqual(stats_resp.status, 200)
        stats_data = await stats_resp.json()
        self.assertEqual(len(stats_data["journal_history"]), 3)
        self.assertTrue(stats_data["daily_verse"]["read"])

    async def test_effective_verse_date_switches_at_five_am(self):
        import pytz
        from datetime import date
        from main import _effective_verse_date

        kyiv = pytz.timezone("Europe/Kyiv")
        u = User(id=999001, first_name="Test", timezone="Europe/Kyiv")
        self.assertEqual(
            _effective_verse_date(u, kyiv.localize(datetime(2026, 12, 2, 3, 0))),
            date(2026, 12, 1),
        )
        self.assertEqual(
            _effective_verse_date(u, kyiv.localize(datetime(2026, 12, 2, 4, 59))),
            date(2026, 12, 1),
        )
        self.assertEqual(
            _effective_verse_date(u, kyiv.localize(datetime(2026, 12, 2, 5, 0))),
            date(2026, 12, 2),
        )

    async def test_session_limit_minutes_weekdays_vs_weekends(self):
        import pytz
        from main import _session_limit_minutes

        kyiv = pytz.timezone("Europe/Kyiv")
        u = User(id=999002, first_name="Test", timezone="Europe/Kyiv")
        weekday_dt = kyiv.localize(datetime(2026, 12, 2, 12, 0))   # среда
        weekend_dt = kyiv.localize(datetime(2026, 12, 5, 12, 0))   # суббота

        for app_name in ("Instagram", "X", "TikTok", "Threads", "YouTube"):
            self.assertEqual(_session_limit_minutes(u, app_name, weekday_dt), 30, app_name)
            self.assertEqual(_session_limit_minutes(u, app_name, weekend_dt), 60, app_name)

        for other_app in ("Telegram", "App Store", "Firefox", ""):
            self.assertIsNone(_session_limit_minutes(u, other_app, weekday_dt), other_app)

    async def test_intercept_pass_session_format_returns_allow_minutes(self):
        await self.client.request(
            "POST", "/api/daily_verse/read", headers={"X-App-Token": self.app_token}, json={}
        )
        block_resp = await self.client.request(
            "GET", f"/api/intercept_pass?fmt=session&app=Instagram&token={self.app_token}"
        )
        self.assertEqual(await block_resp.text(), "BLOCK")

        await self.client.request(
            "POST",
            "/api/intercept_choice",
            headers={"X-App-Token": self.app_token},
            json={
                "choice": "purpose",
                "source_app": "Instagram",
                "reason": "Ответить на сообщение по работе и выйти",
            },
        )
        ig_resp = await self.client.request(
            "GET", f"/api/intercept_pass?fmt=session&app=Instagram&token={self.app_token}"
        )
        self.assertIn(await ig_resp.text(), {"ALLOW_30", "ALLOW_60"})

        tg_resp = await self.client.request(
            "GET", f"/api/intercept_pass?fmt=session&app=Telegram&token={self.app_token}"
        )
        self.assertEqual(await tg_resp.text(), "ALLOW")

        # Пока пропуск активен — даже таймерный возврат отвечает IGNORE
        timer_during = await self.client.request(
            "GET", f"/api/intercept_pass?fmt=timer_check&app=YouTube&token={self.app_token}"
        )
        self.assertEqual(await timer_during.text(), "IGNORE")

        # Когда пропуск истёк: для YouTube/Instagram/TikTok/Threads/X -> REDIRECT, для Discord/Telegram -> IGNORE
        from main import _INTERCEPT_PASSES
        _INTERCEPT_PASSES.clear()

        timer_yt = await self.client.request(
            "GET", f"/api/intercept_pass?fmt=timer_check&app=YouTube&token={self.app_token}"
        )
        self.assertEqual(await timer_yt.text(), "REDIRECT")

        timer_dc = await self.client.request(
            "GET", f"/api/intercept_pass?fmt=timer_check&app=Discord&token={self.app_token}"
        )
        self.assertEqual(await timer_dc.text(), "IGNORE")

    async def test_work_pass_for_telegram_instagram_threads_without_db_log(self):
        from main import _INTERCEPT_PASSES, _INTERCEPT_PASS_LIMIT_MINUTES

        _INTERCEPT_PASSES.clear()
        _INTERCEPT_PASS_LIMIT_MINUTES.clear()

        # Пока не отмечен стих дня, пропуск "по работе" тоже закрыт
        blocked_verse = await self.client.request(
            "POST",
            "/api/intercept_choice",
            headers={"X-App-Token": self.app_token},
            json={"choice": "work", "source_app": "Telegram"},
        )
        self.assertEqual(blocked_verse.status, 403)
        self.assertTrue((await blocked_verse.json()).get("verse_required"))

        verse_resp = await self.client.request(
            "POST",
            "/api/daily_verse/read",
            headers={"X-App-Token": self.app_token},
            json={},
        )
        self.assertEqual(verse_resp.status, 200)

        # Для других приложений кнопка "по работе" недоступна
        for disallowed_app in ("TikTok", "YouTube", "Discord"):
            bad_app = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "work", "source_app": disallowed_app},
            )
            self.assertEqual(bad_app.status, 400, f"Expected 400 for {disallowed_app}")

        # Для Telegram, Instagram и Threads даётся пропуск на 1 час (3600 с) без причины и без записи в БД
        for allowed_app, expected_session in (
            ("Telegram", "ALLOW"),
            ("Instagram", "ALLOW_60"),
            ("Threads", "ALLOW_60"),
        ):
            ok_resp = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "work", "source_app": allowed_app},
            )
            self.assertEqual(ok_resp.status, 200, f"Failed for {allowed_app}")
            data = await ok_resp.json()
            self.assertTrue(data["success"])
            self.assertEqual(data["choice"], "work")
            self.assertEqual(data["reason"], "Работа")
            self.assertEqual(data["allow_seconds"], 3600)

            sess = await self.client.request(
                "GET", f"/api/intercept_pass?fmt=session&app={allowed_app}&token={self.app_token}"
            )
            self.assertEqual(await sess.text(), expected_session)

            json_pass = await self.client.request(
                "GET", f"/api/intercept_pass?app={allowed_app}&token={self.app_token}"
            )
            json_data = await json_pass.json()
            self.assertTrue(json_data["allow"])
            self.assertGreater(json_data["remaining_seconds"], 3500)

        # Рабочий пропуск привязан только к выбранным приложениям и НЕ открывает TikTok
        tiktok_sess = await self.client.request(
            "GET", f"/api/intercept_pass?fmt=session&app=TikTok&token={self.app_token}"
        )
        self.assertEqual(await tiktok_sess.text(), "BLOCK")

        # Никаких записей в JournalEntry быть не должно
        async with self.session_factory() as session:
            entries = (
                await session.execute(select(JournalEntry).where(JournalEntry.user_id == self.user_id))
            ).scalars().all()
            self.assertEqual(len(entries), 0)

        # После истечения пропуска таймер снова возвращает REDIRECT для Instagram/Threads
        _INTERCEPT_PASSES.clear()
        _INTERCEPT_PASS_LIMIT_MINUTES.clear()
        for timed_app in ("Instagram", "Threads"):
            timer_resp = await self.client.request(
                "GET", f"/api/intercept_pass?fmt=timer_check&app={timed_app}&token={self.app_token}"
            )
            self.assertEqual(await timer_resp.text(), "REDIRECT")

    async def test_idle_time_pass_tracking_periods_and_early_finish(self):
        from main import _INTERCEPT_PASSES, _INTERCEPT_PASS_LIMIT_MINUTES
        from services import recovery_tasks

        _INTERCEPT_PASSES.clear()
        _INTERCEPT_PASS_LIMIT_MINUTES.clear()

        current_now = datetime(2026, 12, 13, 14, 0, 0)
        with patch.object(recovery_tasks, "server_now", side_effect=lambda: current_now):
            # До отметки стиха дня кнопка пустого времяпрепровождения тоже закрыта
            blocked_resp = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "idle", "source_app": "YouTube", "duration_minutes": 12},
            )
            self.assertEqual(blocked_resp.status, 403)
            self.assertTrue((await blocked_resp.json()).get("verse_required"))

            verse_resp = await self.client.request(
                "POST",
                "/api/daily_verse/read",
                headers={"X-App-Token": self.app_token},
                json={},
            )
            self.assertEqual(verse_resp.status, 200)

            # Прежние и произвольные интервалы отклоняются
            for bad_minutes in (10, 15, 30, 60, 99, "bad"):
                bad_dur = await self.client.request(
                    "POST",
                    "/api/intercept_choice",
                    headers={"X-App-Token": self.app_token},
                    json={"choice": "idle", "source_app": "YouTube", "duration_minutes": bad_minutes},
                )
                self.assertEqual(bad_dur.status, 400, f"Expected 400 for duration={bad_minutes!r}")

            # Допустимый выбор на 12 мин без ввода текстовой причины
            idle_resp = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "idle", "source_app": "YouTube", "duration_minutes": 12},
            )
            self.assertEqual(idle_resp.status, 200)
            payload = await idle_resp.json()
            self.assertTrue(payload["success"])
            self.assertEqual(payload["choice"], "idle")
            self.assertEqual(payload["duration_minutes"], 12)
            self.assertEqual(payload["allow_seconds"], 720)
            self.assertIsNotNone(payload["idle_log_id"])
            self.assertIsInstance(payload["idle_time"]["weekly_opportunity_quote"], str)
            self.assertIn("за 7 дней", payload["idle_time"]["weekly_opportunity_quote"])

            # В JournalEntry текстовая заметка не дублируется
            async with self.session_factory() as session:
                journal_entries = (
                    await session.execute(select(JournalEntry).where(JournalEntry.user_id == self.user_id))
                ).scalars().all()
                self.assertEqual(len(journal_entries), 0)
                idle_rows = (
                    await session.execute(select(IdleTimeLog).where(IdleTimeLog.user_id == self.user_id))
                ).scalars().all()
                self.assertEqual(len(idle_rows), 1)
                self.assertEqual(idle_rows[0].source_app, "YouTube")
                self.assertEqual(idle_rows[0].planned_minutes, 12)

            # Пропуск активен только для YouTube и на 12 мин
            yt_sess = await self.client.request(
                "GET", f"/api/intercept_pass?fmt=session&app=YouTube&token={self.app_token}"
            )
            self.assertEqual(await yt_sess.text(), "ALLOW_12")
            tt_sess = await self.client.request(
                "GET", f"/api/intercept_pass?fmt=session&app=TikTok&token={self.app_token}"
            )
            self.assertEqual(await tt_sess.text(), "BLOCK")

            stats_resp = await self.client.request("GET", "/api/stats", headers={"X-App-Token": self.app_token})
            self.assertEqual(stats_resp.status, 200)
            stats_data = await stats_resp.json()
            self.assertIsNotNone(stats_data["idle_time"]["active_session"])
            self.assertEqual(stats_data["idle_time"]["active_session"]["source_app"], "YouTube")
            self.assertEqual(stats_data["idle_time"]["periods"]["today"]["sessions"], 1)

            # Спустя 9 минут досрочно завершаем сессию
            current_now = datetime(2026, 12, 13, 14, 9, 0)
            finish_resp = await self.client.request(
                "POST",
                "/api/idle_time/finish",
                headers={"X-App-Token": self.app_token},
                json={"log_id": payload["idle_log_id"]},
            )
            self.assertEqual(finish_resp.status, 200)
            finish_data = await finish_resp.json()
            self.assertEqual(finish_data["closed_count"], 1)
            self.assertEqual(finish_data["closed_minutes"], 9)
            self.assertIsNone(finish_data["idle_time"]["active_session"])
            self.assertEqual(finish_data["idle_time"]["periods"]["today"]["minutes"], 9)
            self.assertEqual(finish_data["idle_time"]["by_app"]["today"][0]["app"], "YouTube")

            # После досрочного завершения доступ сразу снова блокируется, а повторная попытка упирается в паузу
            yt_after = await self.client.request(
                "GET", f"/api/intercept_pass?fmt=session&app=YouTube&token={self.app_token}"
            )
            self.assertEqual(await yt_after.text(), "BLOCK")

            cooldown_resp = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "idle", "source_app": "YouTube", "duration_minutes": 8},
            )
            self.assertEqual(cooldown_resp.status, 429)
            cd_data = await cooldown_resp.json()
            self.assertTrue(cd_data.get("idle_blocked"))
            self.assertEqual(cd_data.get("block_reason"), "cooldown")

    async def test_idle_time_guardrails_night_cooldown_and_daily_cap(self):
        from main import _INTERCEPT_PASSES, _INTERCEPT_PASS_LIMIT_MINUTES
        from services import idle_stats, recovery_tasks

        _INTERCEPT_PASSES.clear()
        _INTERCEPT_PASS_LIMIT_MINUTES.clear()

        user = User(id=777002, first_name="Guard", timezone="Europe/Kyiv")

        # 1. Ночной замок 22:00–08:00
        for night_dt in (datetime(2026, 12, 13, 22, 5, 0), datetime(2026, 12, 13, 7, 55, 0)):
            allowed, status_code, reason, _ = idle_stats.check_idle_allowance(user, [], 12, now_srv=night_dt)
            self.assertFalse(allowed)
            self.assertEqual((status_code, reason), (403, "night"))

        allowed_morn, status_morn, reason_morn, _ = idle_stats.check_idle_allowance(
            user, [], 12, now_srv=datetime(2026, 12, 13, 8, 5, 0)
        )
        self.assertTrue(allowed_morn)
        self.assertEqual((status_morn, reason_morn), (200, None))

        # 2. Проверка через API: ночной замок, пауза, дневной лимит 20 мин / 2 сессии и сброс в 05:00
        current_now = datetime(2026, 12, 13, 22, 15, 0)
        with patch.object(recovery_tasks, "server_now", side_effect=lambda: current_now):
            await self.client.request("POST", "/api/daily_verse/read", headers={"X-App-Token": self.app_token}, json={})
            night_api = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "idle", "source_app": "Instagram", "duration_minutes": 12},
            )
            self.assertEqual(night_api.status, 403)
            self.assertEqual((await night_api.json()).get("block_reason"), "night")

            # Днём: 10:00 первый заход на 12 мин (заканчивается в 10:12)
            current_now = datetime(2026, 12, 14, 10, 0, 0)
            await self.client.request("POST", "/api/daily_verse/read", headers={"X-App-Token": self.app_token}, json={})
            first_ok = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "idle", "source_app": "Instagram", "duration_minutes": 12},
            )
            self.assertEqual(first_ok.status, 200)

            # Спустя 78 мин после окончания 12-мин сессии (в 11:30) ещё действует пауза 120 мин
            current_now = datetime(2026, 12, 14, 11, 30, 0)
            too_soon = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "idle", "source_app": "Instagram", "duration_minutes": 8},
            )
            self.assertEqual(too_soon.status, 429)
            self.assertEqual((await too_soon.json()).get("block_reason"), "cooldown")

            # Спустя 123 мин после окончания (в 12:15) ещё 12 мин не влезают в лимит 20 мин -> daily_limit
            current_now = datetime(2026, 12, 14, 12, 15, 0)
            over_cap = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "idle", "source_app": "Instagram", "duration_minutes": 12},
            )
            self.assertEqual(over_cap.status, 429)
            self.assertEqual((await over_cap.json()).get("block_reason"), "daily_limit")

            # Заход на 8 мин (12 + 8 = 20) проходит
            second_ok = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "idle", "source_app": "Instagram", "duration_minutes": 8},
            )
            self.assertEqual(second_ok.status, 200)

            # После паузы (14:30) 3-я попытка в те же сутки отклоняется по дневной квоте
            current_now = datetime(2026, 12, 14, 14, 30, 0)
            third_blocked = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "idle", "source_app": "Instagram", "duration_minutes": 8},
            )
            self.assertEqual(third_blocked.status, 429)
            self.assertEqual((await third_blocked.json()).get("block_reason"), "daily_limit")

            # На следующий день в 08:10 (после сброса в 05:00 и окончания ночного замка) снова открывается
            current_now = datetime(2026, 12, 15, 8, 10, 0)
            await self.client.request("POST", "/api/daily_verse/read", headers={"X-App-Token": self.app_token}, json={})
            next_day_ok = await self.client.request(
                "POST",
                "/api/intercept_choice",
                headers={"X-App-Token": self.app_token},
                json={"choice": "idle", "source_app": "Instagram", "duration_minutes": 8},
            )
            self.assertEqual(next_day_ok.status, 200)

    async def test_idle_stats_aggregates_different_periods(self):
        from services import idle_stats

        now_srv = datetime(2026, 12, 10, 15, 0, 0)
        user = User(id=777001, first_name="Micha", timezone="Europe/Kyiv")
        today = now_srv.date()

        logs = [
            IdleTimeLog(
                user_id=user.id,
                entry_date=today,
                source_app="YouTube",
                started_at=now_srv - timedelta(hours=2),
                ended_at=now_srv - timedelta(hours=1, minutes=45),
                planned_minutes=15,
                duration_minutes=15,
            ),
            IdleTimeLog(
                user_id=user.id,
                entry_date=today - timedelta(days=2),
                source_app="Instagram",
                started_at=now_srv - timedelta(days=2),
                ended_at=now_srv - timedelta(days=2) + timedelta(minutes=30),
                planned_minutes=30,
                duration_minutes=30,
            ),
            IdleTimeLog(
                user_id=user.id,
                entry_date=today - timedelta(days=9),
                source_app="TikTok",
                started_at=now_srv - timedelta(days=9),
                ended_at=now_srv - timedelta(days=9) + timedelta(minutes=60),
                planned_minutes=60,
                duration_minutes=60,
            ),
            IdleTimeLog(
                user_id=user.id,
                entry_date=today - timedelta(days=45),
                source_app="YouTube",
                started_at=now_srv - timedelta(days=45),
                ended_at=now_srv - timedelta(days=45) + timedelta(minutes=45),
                planned_minutes=60,
                duration_minutes=45,
            ),
        ]

        summary = idle_stats.build_idle_stats(user, logs, now_srv=now_srv)
        self.assertEqual(summary["periods"]["today"]["minutes"], 15)
        self.assertEqual(summary["periods"]["week"]["minutes"], 45)
        self.assertEqual(summary["periods"]["prev_week"]["minutes"], 60)
        self.assertEqual(summary["periods"]["month"]["minutes"], 105)
        self.assertEqual(summary["periods"]["all_time"]["minutes"], 150)
        self.assertEqual(summary["periods"]["all_time"]["formatted"], "2 ч 30 мин")
        self.assertEqual(summary["by_app"]["all_time"][0]["app"], "YouTube")
        self.assertEqual(summary["by_app"]["all_time"][0]["minutes"], 60)
        self.assertEqual(len(summary["daily_7d"]), 7)
        self.assertEqual(len(summary["weekly_4w"]), 4)
        self.assertGreaterEqual(len(summary["monthly_6m"]), 2)
        self.assertIsNotNone(summary["weekly_opportunity_quote"])
        self.assertIn("45 мин", summary["weekly_opportunity_quote"])
        self.assertIn("за 7 дней", summary["weekly_opportunity_quote"])

        # Если за 7 дней пустого времени не было (только более старые записи), 7-дневная цитата отсутствует
        old_only_summary = idle_stats.build_idle_stats(user, logs[2:], now_srv=now_srv)
        self.assertIsNone(old_only_summary["weekly_opportunity_quote"])

    def test_weekly_opportunity_quote_tiers(self):
        from services import idle_stats

        self.assertIsNone(idle_stats.build_weekly_opportunity_quote(0))
        self.assertIsNone(idle_stats.build_weekly_opportunity_quote(-5))

        for mins in (15, 30, 60, 120, 240, 400):
            quote = idle_stats.build_weekly_opportunity_quote(mins)
            self.assertIsNotNone(quote)
            self.assertIn("за 7 дней", quote)
            self.assertIn(idle_stats.format_minutes(mins), quote)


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
        self.assertIn("/webapp/index.html#token=", text)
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


class TestPurePathIosProjectConfig(unittest.TestCase):
    def test_ios_project_has_single_target_url_scheme_and_icon(self):
        ios_dir = Path(__file__).parent.parent / "ios"
        project_yml = (ios_dir / "project.yml").read_text(encoding="utf-8")
        self.assertIn("PRODUCT_BUNDLE_IDENTIFIER: dev.purepath.ios", project_yml)
        self.assertNotIn("PurePathBlocker", project_yml)
        self.assertFalse((ios_dir / "PurePathBlocker").exists())

        with (ios_dir / "PurePath" / "Info.plist").open("rb") as f:
            plist = plistlib.load(f)
        schemes = [s for item in plist.get("CFBundleURLTypes", []) for s in item.get("CFBundleURLSchemes", [])]
        self.assertIn("purepath", schemes)

        icon_path = ios_dir / "PurePath" / "Assets.xcassets" / "AppIcon.appiconset" / "AppIcon-1024.png"
        self.assertTrue(icon_path.is_file())
