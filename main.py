import asyncio
import logging
import sys
import os
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BusinessConnection, Message, BotCommand
from sqlalchemy import select, and_
from config.config import settings

# 1. Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Проверяем заполненность настроек
if settings.bot_token == "your_bot_token_here":
    logger.warning("!!! ВНИМАНИЕ !!! BOT_TOKEN не установлен в файле .env! Бот не сможет запуститься.")

# 2. Инициализация Bot и Dispatcher (до импорта хэндлеров, чтобы избежать циклов)
bot = Bot(token=settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())

# 3. Импорт остальных компонентов после инициализации глобальных объектов
from database.db_helper import db_helper
from handlers.common import router as common_router
from handlers.tracker import router as tracker_router
from handlers.checkin import router as checkin_router
from handlers.panic import router as panic_router
from handlers.journal import router as journal_router
from handlers.recovery import router as recovery_router
from services.userbot_client import userbot
from services.scheduler import setup_scheduler, scheduler
from services import recovery_tasks, relapse_stats, sos_cards, user_plans, app_auth, idle_stats

async def set_commands(bot: Bot):
    """Настройка команд меню бота"""
    commands = [
        BotCommand(command="start", description="🏠 Главное меню"),
        BotCommand(command="covenant", description="📜 Соглашение совести"),
        BotCommand(command="panic", description="🆘 SOS / Духовная помощь"),
        BotCommand(command="app", description="📱 Подключить iPhone (PurePath)"),
        BotCommand(command="settings", description="⚙️ Настройки"),
        BotCommand(command="cancel", description="❌ Отменить операцию")
    ]
    await bot.set_my_commands(commands)
    logger.info("Команды меню бота успешно установлены.")

async def on_startup():
    """Действия при запуске бота"""
    logger.info("Запуск инициализации базы данных...")
    await db_helper.init_db()

    logger.info("Проверка одноразового сброса истории (19.11.2026)...")
    await db_helper.apply_nov_2026_fresh_start_reset()

    logger.info("Проверка фиксации срыва за 24.11.2026 (Искушение в интернете)...")
    await db_helper.apply_nov_2026_24_relapse_record()

    logger.info("Проверка переноса аккаунта (5037862619 -> 8215716011)...")
    await db_helper.transfer_user_account(5037862619, 8215716011)

    logger.info("Снятие старого webhook (если был установлен)...")
    try:
        await bot.delete_webhook(drop_pending_updates=True)
    except Exception as e:
        logger.warning(f"Не удалось удалить webhook при старте: {e}")
    
    logger.info("Настройка команд меню...")
    await set_commands(bot)
    
    logger.info("Запуск планировщика чек-инов...")
    setup_scheduler()
    
    logger.info("Бот успешно инициализирован и готов к работе!")

async def on_shutdown():
    """Действия при завершении работы бота"""
    logger.info("Остановка планировщика...")
    if scheduler.running:
        scheduler.shutdown()
        
    logger.info("Закрытие соединений с БД...")
    await db_helper.dispose()
    
    logger.info("Завершение работы.")

# --- ОБРАБОТЧИКИ СОБЫТИЙ TELEGRAM BUSINESS ---

@dp.business_connection()
async def handle_business_connection(connection: BusinessConnection):
    """Срабатывает, когда пользователь подключает/отключает бота в 'Автоматизации чатов'"""
    user_id = connection.user.id
    is_enabled = connection.is_enabled
    connection_id = connection.id
    
    from database.models import User
    async with db_helper.session_factory() as session:
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        
        if user:
            if is_enabled:
                user.business_connection_id = connection_id
                logger.info(f"Бизнес-соединение {connection_id} успешно сохранено для пользователя {user_id}")
            else:
                user.business_connection_id = None
                logger.info(f"Бизнес-соединение отключено для пользователя {user_id}")
            await session.commit()

@dp.business_message()
async def handle_business_message(message: Message):
    """Срабатывает при отправке/получении сообщений в чатах, привязанных к бизнес-аккаунту"""
    connection_id = message.business_connection_id
    user_id = message.from_user.id  # Владелец бизнес-аккаунта
    
    from database.models import User, CheckInLog
    from datetime import datetime, timedelta
    
    async with db_helper.session_factory() as session:
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        
        # Проверяем, что сообщение отправлено активным пользователем, подключившим этого бота
        if not user or not user.is_active or user.business_connection_id != connection_id:
            return
            
        # Проверяем наличие активного ожидающего чек-ина
        checkin_result = await session.execute(
            select(CheckInLog)
            .where(
                and_(
                    CheckInLog.user_id == user_id,
                    CheckInLog.status == "pending"
                )
            )
        )
        active_checkin = checkin_result.scalars().first()
        
        if active_checkin:
            now = datetime.now()
            if not user.activity_start:
                user.activity_start = now
            user.activity_last = now
            await session.commit()

# --- ВЕБ-СЕРВЕР И API ДЛЯ DASHBOARD (WEBAPP) ---

import hmac
import hashlib
import html
import json
import re
import time
from urllib.parse import parse_qsl
from datetime import datetime, date, timedelta
from database.models import User, CheckInLog, RelapseLog, JournalEntry, IdleTimeLog

# Сколько живет подпись Telegram с момента открытия Mini App
INIT_DATA_MAX_AGE_SECONDS = 24 * 60 * 60

AUTH_ERROR_TEXT = "Нет доступа. Закройте приложение и откройте его заново из чата с ботом."

def validate_telegram_init_data(init_data: str, bot_token: str) -> dict | None:
    """
    Проверяет валидность строки initData от Telegram WebApp по алгоритму:
    1. Ключ = HMAC-SHA256("WebAppData", bot_token)
    2. Хеш = HMAC-SHA256(ключ, отсортированные пары "ключ=значение")
    3. Сравнение с hash из initData (безопасное по времени через hmac.compare_digest)
    4. Подпись не старше INIT_DATA_MAX_AGE_SECONDS (поле auth_date)

    Возвращает словарь с распарсенными данными пользователя (dict) при успехе,
    либо None при невалидной или просроченной подписи и при ошибке.
    """
    if not init_data or not bot_token:
        return None
        
    try:
        parsed_data = dict(parse_qsl(init_data, keep_blank_values=True))
        if "hash" not in parsed_data:
            return None
            
        received_hash = parsed_data.pop("hash")
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed_data.items()))
        
        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        calculated_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        
        if not hmac.compare_digest(calculated_hash, received_hash):
            return None

        if time.time() - int(parsed_data.get("auth_date", 0)) > INIT_DATA_MAX_AGE_SECONDS:
            return None

        user_raw = parsed_data.get("user")
        if user_raw:
            try:
                user_dict = json.loads(user_raw)
                return user_dict
            except Exception:
                pass
        return parsed_data
    except Exception as e:
        logger.warning(f"Ошибка при валидации initData Telegram: {e}")
        return None

def _extract_app_token(request: web.Request) -> str | None:
    token = request.headers.get("X-App-Token")
    if token and token.strip():
        return token.strip()
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        bearer = auth_header[7:].strip()
        if bearer:
            return bearer
    return None


def extract_authenticated_user_id(request: web.Request) -> tuple[int | None, web.Response | None]:
    """
    Определяет пользователя по подписанному Telegram initData (X-Telegram-Init-Data)
    либо по подписанному токену приложения PurePath (X-App-Token / Bearer).
    user_id из query и тела запроса игнорируется.

    Возвращает (user_id, None) при успехе или (None, 401 Response).
    """
    user_info = validate_telegram_init_data(
        request.headers.get("X-Telegram-Init-Data"), settings.bot_token
    )
    try:
        user_id = int(user_info.get("id"))
    except (AttributeError, ValueError, TypeError):
        user_id = 0

    if user_id <= 0:
        app_token = _extract_app_token(request)
        if app_token:
            user_id = app_auth.validate_app_token(app_token, settings.bot_token) or 0

    if user_id <= 0:
        return None, web.json_response({"error": AUTH_ERROR_TEXT}, status=401)
    return user_id, None

def _apply_no_cache_headers(headers):
    headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    headers["Pragma"] = "no-cache"
    headers["Expires"] = "0"

@web.middleware
async def no_cache_webapp_middleware(request, handler):
    """Запрещает Telegram WebView агрессивно кэшировать HTML/CSS/JS статики"""
    is_webapp = request.path.startswith("/webapp") or request.path == "/dashboard"
    try:
        response = await handler(request)
        if is_webapp:
            _apply_no_cache_headers(response.headers)
        return response
    except web.HTTPException as exc:
        if is_webapp:
            _apply_no_cache_headers(exc.headers)
        raise

async def handle_ping(request):
    return web.Response(text="OK")

async def handle_webapp(request):
    """Служба отдачи HTML-страницы дашборда с перенаправлением на статический путь"""
    raise web.HTTPFound("/webapp/index.html?v=20261213-3")


CLOUDFLARE_FAMILY_MOBILECONFIG = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>PayloadContent</key>
    <array>
        <dict>
            <key>DNSSettings</key>
            <dict>
                <key>DNSProtocol</key>
                <string>HTTPS</string>
                <key>ServerURL</key>
                <string>https://family.cloudflare-dns.com/dns-query</string>
                <key>ServerAddresses</key>
                <array>
                    <string>1.1.1.3</string>
                    <string>1.0.0.3</string>
                </array>
            </dict>
            <key>PayloadDescription</key>
            <string>Бесплатный шифрованный Cloudflare for Families DNS (блокировка 18+ сайтов без CGNAT-лимитов)</string>
            <key>PayloadDisplayName</key>
            <string>PurePath — Cloudflare Family DNS</string>
            <key>PayloadIdentifier</key>
            <string>dev.purepath.dns.cloudflare.family</string>
            <key>PayloadType</key>
            <string>com.apple.dnsSettings.managed</string>
            <key>PayloadUUID</key>
            <string>7c9e2b14-4d10-4a8e-9b1c-83a11f4c1101</string>
            <key>PayloadVersion</key>
            <integer>1</integer>
            <key>ProhibitDisablement</key>
            <false/>
        </dict>
    </array>
    <key>PayloadDescription</key>
    <string>Стабильная системная фильтрация 18+ доменов на iPhone через Cloudflare for Families (1.1.1.3)</string>
    <key>PayloadDisplayName</key>
    <string>PurePath Family DNS (Cloudflare)</string>
    <key>PayloadIdentifier</key>
    <string>dev.purepath.profile.dns.cloudflare.family</string>
    <key>PayloadRemovalDisallowed</key>
    <false/>
    <key>PayloadType</key>
    <string>Configuration</string>
    <key>PayloadUUID</key>
    <string>c4810a22-91f0-4c77-8a1e-44d2e9b52202</string>
    <key>PayloadVersion</key>
    <integer>1</integer>
</dict>
</plist>
"""


async def handle_dns_family_mobileconfig(request):
    """Отдаёт бесплатный iOS-профиль Cloudflare for Families DNS (1.1.1.3)"""
    return web.Response(
        text=CLOUDFLARE_FAMILY_MOBILECONFIG,
        headers={
            "Content-Type": "application/x-apple-aspen-config; charset=utf-8",
            "Content-Disposition": 'attachment; filename="purepath-cloudflare-family.mobileconfig"',
            "Cache-Control": "no-store",
        },
    )


def _serve_shortcut_file(filename: str) -> web.Response:
    shortcut_path = os.path.join(os.path.dirname(__file__), "webapp", filename)
    if not os.path.isfile(shortcut_path):
        return web.json_response({"error": "Shortcut bundle not found"}, status=404)
    with open(shortcut_path, "rb") as f:
        data = f.read()
    return web.Response(
        body=data,
        headers={
            "Content-Type": "application/x-apple-shortcut",
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


async def handle_purepath_shortcut(request):
    """Отдаёт подписанный файл основной команды перехвата (AEA1) для импорта в 1 тап"""
    return _serve_shortcut_file("PurePath.shortcut")


async def handle_purepath_timer_shortcut(request):
    """Отдаёт подписанный файл команды возврата по окончании таймера Фокусирования (AEA1)"""
    return _serve_shortcut_file("PurePathTimer.shortcut")


async def handle_purepath_web_shortcut(request):
    """Отдаёт подписанную резервную команду перехвата через Safari (без подписи iOS-приложения)"""
    return _serve_shortcut_file("PurePathWeb.shortcut")


async def handle_purepath_web_timer_shortcut(request):
    """Отдаёт подписанную резервную команду возврата по таймеру через Safari"""
    return _serve_shortcut_file("PurePathWebTimer.shortcut")


def _serve_webapp_file(filename: str, content_type: str) -> web.Response:
    file_path = os.path.join(os.path.dirname(__file__), "webapp", filename)
    if not os.path.isfile(file_path):
        return web.json_response({"error": f"{filename} not found"}, status=404)
    with open(file_path, "rb") as f:
        data = f.read()
    headers = {"Content-Type": content_type}
    _apply_no_cache_headers(headers)
    return web.Response(body=data, headers=headers)


async def handle_pwa_manifest(request):
    """Отдаёт PWA-манифест PurePath с корректным MIME-типом"""
    return _serve_webapp_file("manifest.webmanifest", "application/manifest+json; charset=utf-8")


async def handle_service_worker(request):
    """Отдаёт Service Worker для офлайн-работы резервной PWA-версии"""
    return _serve_webapp_file("sw.js", "application/javascript; charset=utf-8")

async def handle_api_stats(request):
    """API получения статистики пользователя для WebApp"""
    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp

    async with db_helper.session_factory() as session:
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        
        if not user:
            return web.json_response({"error": "User not found"}, status=404)
            
        # 1. Вычисляем текущий стрик
        delta = datetime.now() - user.streak_start
        days = delta.days
        hours, remainder = divmod(delta.seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        
        if days > 0:
            streak_str = f"{days} дн. {hours} ч."
        elif hours > 0:
            streak_str = f"{hours} ч. {minutes} мин."
        else:
            streak_str = f"{minutes} мин."
            
        # 2. Получаем историю чек-инов за последние 30 дней
        today = date.today()
        start_date = today - timedelta(days=29)
        
        checkins_result = await session.execute(
            select(CheckInLog)
            .where(
                and_(
                    CheckInLog.user_id == user_id,
                    CheckInLog.checkin_date >= start_date
                )
            )
        )
        checkins = {c.checkin_date: (c.status, c.excuse_reason) for c in checkins_result.scalars().all()}
        
        # 3. Получаем срывы за последние 30 дней
        relapses_result = await session.execute(
            select(RelapseLog)
            .where(
                and_(
                    RelapseLog.user_id == user_id,
                    RelapseLog.timestamp >= datetime.combine(start_date, datetime.min.time())
                )
            )
        )
        relapses = relapses_result.scalars().all()
        
        # Считаем срывы по дням
        relapse_by_day = {}
        for r in relapses:
            r_date = r.timestamp.date()
            relapse_by_day[r_date] = relapse_by_day.get(r_date, 0) + 1
            
        # 4. Составляем список дней для календаря (30 дней)
        calendar_days = []
        for i in range(30):
            day_date = start_date + timedelta(days=i)
            status = "no-data"
            relapse_count = relapse_by_day.get(day_date, 0)
            excuse_reason = None
            
            if relapse_count > 0:
                status = "relapsed"
            elif day_date in checkins:
                ch_status, ch_excuse = checkins[day_date]
                excuse_reason = ch_excuse
                if ch_status == "clean":
                    status = "clean"
                elif ch_status == "relapsed":
                    status = "relapsed"
                    
            calendar_days.append({
                "date": day_date.isoformat(),
                "status": status,
                "relapse_count": relapse_count,
                "excuse_reason": excuse_reason
            })
            
        # 5. Группируем триггеры срывов (всего за все время)
        all_relapses_result = await session.execute(
            select(RelapseLog).where(RelapseLog.user_id == user_id)
        )
        all_relapses = all_relapses_result.scalars().all()

        triggers = {}
        for r in all_relapses:
            if not r.trigger_reason:
                continue
            clean_reason = relapse_stats.normalize_trigger(r.trigger_reason)
            triggers[clean_reason] = triggers.get(clean_reason, 0) + 1
        timing = relapse_stats.relapse_timing(user, all_relapses)
        plans = user_plans.plans_payload(await user_plans.get_plans(session, user_id))

        # 6. Получаем историю дневника и настройки
        from database.models import JournalEntry
        from sqlalchemy import desc
        
        journal_result = await session.execute(
            select(JournalEntry)
            .where(JournalEntry.user_id == user_id)
            .order_by(desc(JournalEntry.entry_date), desc(JournalEntry.id))
            .limit(15)
        )
        journal_history = [
            {
                "date": entry.entry_date.isoformat(),
                "content": entry.content
            }
            for entry in journal_result.scalars().all()
        ]
        
        partner_display = "НЕ УКАЗАН ⚠️"
        if user.partner_username:
            partner_display = user.partner_username if user.partner_username.isdigit() else f"@{user.partner_username}"
            
        settings_data = {
            "partner_display": partner_display,
            "checkin_time": user.checkin_time,
            "timezone": user.timezone
        }
        
        open_task = await recovery_tasks.get_open_task(session, user_id)
        recovery_task = recovery_tasks.task_payload(user, open_task) if open_task else None
        idle_logs = await idle_stats.get_user_idle_logs(session, user_id)
        idle_time_data = idle_stats.build_idle_stats(user, idle_logs)

        from services.ai_service import ai_service
        ai_quote = await ai_service.generate_daily_motivational_quote(days)
            
        return web.json_response({
            "streak_str": streak_str,
            "total_relapses": user.total_relapses,
            "calendar_days": calendar_days,
            "triggers": triggers,
            "settings": settings_data,
            "journal_history": journal_history,
            "recovery_task": recovery_task,
            "relapse_timing": timing,
            "plans": plans,
            "daily_verse": _daily_verse_payload(user),
            "idle_time": idle_time_data,
            "quote": ai_quote
        })

async def handle_api_save_journal(request):
    try:
        data = await request.json()
    except (ValueError, TypeError, KeyError):
        return web.json_response({"error": "Invalid request payload"}, status=400)

    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp
        
    content = str(data.get("content", "")).strip()
    if not content or len(content) < 5:
        return web.json_response({"error": "Заметка слишком короткая (минимум 5 символов)"}, status=400)
        
    if len(content) > 2000:
        return web.json_response({"error": "Заметка слишком длинная (максимум 2000 символов)"}, status=400)
        
    from database.models import JournalEntry
    from datetime import date
    
    today_date = date.today()
    
    from sqlalchemy import desc
    async with db_helper.session_factory() as session:
        result = await session.execute(
            select(JournalEntry)
            .where(
                and_(
                    JournalEntry.user_id == user_id,
                    JournalEntry.entry_date == today_date,
                    ~JournalEntry.content.startswith("🎯 Вход по делу"),
                )
            )
            .order_by(desc(JournalEntry.id))
        )
        entry = result.scalars().first()
        
        if entry:
            entry.content = content
            entry.created_at = datetime.now()
            action_text = "обновлена"
        else:
            entry = JournalEntry(
                user_id=user_id,
                entry_date=today_date,
                content=content
            )
            session.add(entry)
            action_text = "сохранена"
            
        user_obj = await session.get(User, user_id)
        if user_obj:
            user_obj.consecutive_missed_checkins = 0

        await session.commit()
        
    # Запускаем фоновый анализ записи на предмет компромиссов/самообмана
    async def run_silent_compromise_check():
        try:
            from services.ai_service import ai_service
            
            analysis = await ai_service.analyze_journal_for_compromise(content)
            if analysis.get("detected"):
                # Отправляем предупреждение самому пользователю в чат
                user_warning = (
                    f"⚠️ <b>Обнаружен компромисс и «торги с разумом»!</b>\n\n"
                    f"ИИ-помощник заметил в вашей записи опасные мысли: "
                    f"<i>«{html.escape(str(analysis.get('reason', '')))}»</i>.\n\n"
                    f"Пожалуйста, помните: компромиссы (вроде «посмотрел одним глазком» или поиск самооправданий) — "
                    f"это первый шаг к реальному срыву. Не поддавайтесь уловкам мозга!"
                )
                await bot.send_message(chat_id=user_id, text=user_warning)
        except Exception as e:
            logger.error(f"Ошибка выполнения фоновой проверки компромиссов: {e}")

    asyncio.create_task(run_silent_compromise_check())
        
    return web.json_response({"success": True, "message": f"Заметка успешно {action_text}!"})

async def handle_api_recovery_task(request):
    """Пересказ статьи после срыва из Mini App"""
    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp

    try:
        data = await request.json()
        task_id, summary = data["task_id"], data["summary"]
    except (ValueError, TypeError, KeyError):
        return web.json_response({"error": "Invalid request payload"}, status=400)
    if type(task_id) is not int or not isinstance(summary, str):
        return web.json_response({"error": "Invalid request payload"}, status=400)

    result = await recovery_tasks.submit_summary(user_id, task_id, summary)
    if result.status != "done":
        status = {"not_found": 404, "closed": 409}.get(result.status, 400)
        return web.json_response({"error": recovery_tasks.SUBMIT_ERRORS[result.status]}, status=status)
    return web.json_response({"success": True, "late": result.late})

async def _plans_response(user_id: int):
    async with db_helper.session_factory() as session:
        plans = user_plans.plans_payload(await user_plans.get_plans(session, user_id))
    return web.json_response({"success": True, "plans": plans})

async def handle_api_add_plan(request):
    """Новый план «если…, то…» или причина «Ради чего»"""
    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp

    try:
        data = await request.json()
        kind, text = data["kind"], data["text"]
    except (ValueError, TypeError, KeyError):
        return web.json_response({"error": "Invalid request payload"}, status=400)
    if kind not in user_plans.PLAN_KINDS or not isinstance(text, str):
        return web.json_response({"error": "Invalid request payload"}, status=400)

    result = await user_plans.add_plan(user_id, kind, text)
    if result != "added":
        status = {"not_found": 404, "limit": 409}.get(result, 400)
        return web.json_response({"error": user_plans.PLAN_ERRORS[result]}, status=status)
    return await _plans_response(user_id)

async def handle_api_delete_plan(request):
    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp

    try:
        plan_id = (await request.json())["plan_id"]
    except (ValueError, TypeError, KeyError):
        return web.json_response({"error": "Invalid request payload"}, status=400)
    if type(plan_id) is not int:
        return web.json_response({"error": "Invalid request payload"}, status=400)

    if not await user_plans.delete_plan(user_id, plan_id):
        return web.json_response({"error": user_plans.PLAN_ERRORS["not_found"]}, status=404)
    return await _plans_response(user_id)

async def handle_api_log_relapse(request):
    try:
        data = await request.json()
    except (ValueError, TypeError, KeyError):
        return web.json_response({"error": "Invalid request payload"}, status=400)

    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp

    trigger_reason = str(data.get("trigger_reason", "Срыв зафиксирован через Mini App")).strip()[:500]
        
    from database.models import User
    from handlers.tracker import execute_relapse_reset
    
    async with db_helper.session_factory() as session:
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        
        if not user:
            return web.json_response({"error": "User not found"}, status=404)

        user.consecutive_missed_checkins = 0
        await session.commit()
            
    # Отменяем таймер тихой тревоги, если он был активен
    from services.scheduler import scheduler
    try:
        scheduler.remove_job(f"panic_alert_{user_id}")
    except Exception:
        pass

    # Выполняем сброс счетчика чистоты (без автоматических уведомлений напарнику)
    try:
        await execute_relapse_reset(user_id, trigger_reason, bot=bot)
    except Exception as e:
        logger.exception(f"Ошибка при фиксации срыва для пользователя {user_id}: {e}")
        return web.json_response(
            {"success": False, "error": f"Ошибка сервера при сохранении срыва: {e}"},
            status=500
        )
    
    return web.json_response({
        "success": True, 
        "confession_pending": False,
        "message": "Счетчик чистоты сброшен. Пожалуйста, откройте чат с ботом."
    })

async def handle_api_manage_panic(request):
    try:
        data = await request.json()
        action = str(data.get("action", "")).strip()  # "initiate", "start", "helped", "failed", "partner_contacted"
        trigger_reason = str(data.get("trigger_reason", "Тяга во время паники")).strip()[:500]
        if action not in {"initiate", "start", "helped", "failed", "partner_contacted"}:
            return web.json_response({"error": "Invalid request payload"}, status=400)
    except (ValueError, TypeError, KeyError):
        return web.json_response({"error": "Invalid request payload"}, status=400)

    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp
        
    from database.models import User, RelapseLog
    from services.userbot_client import userbot
    from utils.states import Form
    
    async with db_helper.session_factory() as session:
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        
        if not user:
            return web.json_response({"error": "User not found"}, status=404)

        user.consecutive_missed_checkins = 0
        await session.commit()
            
        partner_username = user.partner_username
        business_connection_id = user.business_connection_id
        
        if action == "initiate":
            # Сообщение напарнику отправляется ТОЛЬКО при срыве. При входе в SOS напарник не тревожится.
            return web.json_response({"success": True})
            
        elif action == "start":
            # Три проверенные карточки по причинам срывов, планам и времени суток
            relapses_result = await session.execute(
                select(RelapseLog.trigger_reason).where(RelapseLog.user_id == user_id)
            )
            guidelines = sos_cards.build_sos_cards(
                relapses_result.scalars().all(),
                await user_plans.get_plans(session, user_id),
                recovery_tasks.to_user_time(user, recovery_tasks.server_now()).hour,
            )
            return web.json_response({"success": True, "guidelines": guidelines})
        
    if action == "helped":
        async def send_help_ok():
            try:
                await bot.send_message(
                    chat_id=user_id,
                    text="🎉 <b>Отлично! Ты справился с тягой и защитил свой стрик!</b>\n\nКаждая такая победа делает тебя сильнее."
                )
            except Exception as e:
                logger.error(f"Ошибка отправки сообщения: {e}")
        asyncio.create_task(send_help_ok())
        return web.json_response({"success": True, "message": "Поздравляем с победой над тягой!"})
        
    elif action == "failed":
        from services.scheduler import scheduler
        try:
            scheduler.remove_job(f"panic_alert_{user_id}")
        except Exception:
            pass
            
        return web.json_response({
            "success": True, 
            "relapse": False,
            "message": "Переход к духовному подкреплению. Стрик в безопасности!"
        })
        
    elif action == "partner_contacted":
        async def send_partner_contacted_ok():
            try:
                await bot.send_message(
                    chat_id=user_id,
                    text=(
                        "🤝 <b>Ты проявил зрелость и настоящую верность!</b>\n\n"
                        "Ты не остался один на один с искушением, а обратился за поддержкой к напарнику. "
                        "Твой стрик чистоты продолжается и находится под защитой!\n\n"
                        "<i>«Ведь если один упадёт, другой поможет ему встать»</i> (Экклезиаст 4:10)."
                    )
                )
            except Exception as e:
                logger.error(f"Ошибка отправки сообщения о связи с напарником: {e}")
        asyncio.create_task(send_partner_contacted_ok())
        return web.json_response({
            "success": True,
            "message": "Ты молодец! Стрик сохранен. Держи связь с напарником!"
        })
        
    return web.json_response({"error": "Unknown action"}, status=400)

async def handle_api_accept_covenant(request):
    try:
        data = await request.json()
    except (ValueError, TypeError, KeyError):
        return web.json_response({"error": "Invalid request payload"}, status=400)
        
    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp
        
    # Получаем контекст состояний для пользователя
    state_ctx = dp.fsm.resolve_context(bot, user_id, user_id)
    
    # Удаляем предыдущее сообщение с договором, если оно было сохранено в FSM
    state_data = await state_ctx.get_data()
    msg_id = state_data.get("covenant_msg_id")
    if msg_id:
        try:
            await bot.delete_message(chat_id=user_id, message_id=msg_id)
        except Exception as e:
            logger.warning(f"Не удалось удалить сообщение договора {msg_id} для {user_id}: {e}")
            
    try:
        await bot.send_message(
            chat_id=user_id,
            text=(
                "🕊️ <b>Соглашение совести возобновлено!</b>\n\n"
                "<i>«Скрывающий свои грехи не будет успешен, А к тому, кто признаётся в них "
                "и перестаёт грешить, будет проявлено милосердие»</i> (Притчи 28:13).\n\n"
                "Иегова видит твое искреннее сердце и ценит решимость бороться за духовную чистоту. "
                "Прошлые ошибки отданы в молитве, взгляд устремлен вперед. Твой новый стрик чистоты начался прямо сейчас! Вперед! 💪"
            )
        )
    except Exception as e:
        logger.error(f"Не удалось отправить сообщение о возобновлении соглашения {user_id}: {e}")
        
    return web.json_response({"success": True})

async def handle_api_spiritual_help(request):
    """API получения индивидуальной духовной помощи по типам искушений (wol.jw.org / jw.org)"""
    from services.ai_service import ai_service
    
    body = None
    temptation_type = None
    temptation_types = None
    user_notes = None
    round_param = 1
    
    if request.method == "POST":
        try:
            body = await request.json()
            if isinstance(body, dict):
                temptation_type = body.get("temptation_type")
                temptation_types = body.get("temptation_types")
                user_notes = body.get("user_notes")
                if "round" in body:
                    round_param = int(body.get("round", 1))
        except Exception:
            pass
            
    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp
            
    if not temptation_type:
        temptation_type = request.query.get("temptation_type")
    if not temptation_types and request.query.get("temptation_types"):
        raw_types = request.query.get("temptation_types")
        temptation_types = [t.strip() for t in raw_types.split(",") if t.strip()]
    if not user_notes:
        user_notes = request.query.get("user_notes")
    if "round" in request.query:
        try:
            round_param = int(request.query.get("round", 1))
        except Exception:
            pass
        
    data = await ai_service.generate_spiritual_study_materials(
        temptation_type=temptation_type,
        temptation_types=temptation_types,
        user_notes=user_notes,
        round=round_param
    )
    
    partner_username = None
    if user_id:
        try:
            from database.models import User
            async with db_helper.session_factory() as session:
                user_row = await session.get(User, user_id)
                if user_row and user_row.partner_username:
                    partner_username = user_row.partner_username
        except Exception as e:
            logger.warning(f"Ошибка получения напарника для пользователя {user_id}: {e}")
            
    return web.json_response({
        "ok": True,
        "success": True,
        "round": round_param,
        "partner_username": partner_username,
        "spiritual_thought": data.get("spiritual_thought", ""),
        "spiritual_action": data.get("spiritual_action", ""),
        "temptation_type": data.get("temptation_type", "general"),
        "temptation_types": data.get("temptation_types", []),
        "temptation_title": data.get("temptation_title", "Духовное подкрепление"),
        "primary_material": data.get("primary_material"),
        "materials": data.get("materials", []),
        "sent_to_telegram": False
    })

async def handle_api_spiritual_reflection(request):
    """Сохраняет искренний вывод пользователя после чтения статьи в дневник и проверяет глубину"""
    try:
        data = await request.json()
    except (ValueError, TypeError, KeyError):
        return web.json_response({"error": "Invalid request payload"}, status=400)

    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp

    reflection_text = str(data.get("reflection_text", "")).strip()
    article_title = str(data.get("article_title", "Духовная публикация")).strip()[:200] or "Духовная публикация"

    if len(reflection_text) < 15:
        return web.json_response({
            "success": True,
            "accepted": False,
            "feedback": "Напиши чуть подробнее: что именно из статьи запомнилось, какие стихи задели и какой вывод ты берёшь для себя."
        })

    if len(reflection_text) > 1800:
        reflection_text = reflection_text[:1800]

    from services.ai_service import ai_service
    evaluation = await ai_service.evaluate_article_reflection(article_title, reflection_text)
    if not evaluation.get("accepted"):
        return web.json_response({
            "success": True,
            "accepted": False,
            "feedback": evaluation.get("feedback")
        })

    from database.models import JournalEntry, User
    from datetime import date

    today_date = date.today()
    formatted_block = f"📖 Вывод из статьи «{article_title}»:\n{reflection_text}"

    from sqlalchemy import desc
    async with db_helper.session_factory() as session:
        result = await session.execute(
            select(JournalEntry)
            .where(
                and_(
                    JournalEntry.user_id == user_id,
                    JournalEntry.entry_date == today_date,
                    ~JournalEntry.content.startswith("🎯 Вход по делу"),
                )
            )
            .order_by(desc(JournalEntry.id))
        )
        entry = result.scalars().first()
        if entry:
            combined = f"{entry.content.rstrip()}\n\n{formatted_block}"
            if len(combined) > 2000:
                combined = combined[-2000:]
            entry.content = combined
            entry.created_at = datetime.now()
        else:
            session.add(JournalEntry(
                user_id=user_id,
                entry_date=today_date,
                content=formatted_block[:2000]
            ))

        user_obj = await session.get(User, user_id)
        if user_obj:
            user_obj.consecutive_missed_checkins = 0

        await session.commit()

    feedback_msg = evaluation.get("feedback") or "Спасибо за искренний разбор и внимание к Слову. Вывод сохранён в твой дневник!"

    async def send_reflection_ack():
        try:
            safe_title = html.escape(article_title)
            safe_feedback = html.escape(feedback_msg)
            await bot.send_message(
                chat_id=user_id,
                text=(
                    f"📖 <b>Записан вывод из статьи «{safe_title}»</b>\n\n"
                    f"{safe_feedback}"
                )
            )
        except Exception as e:
            logger.error(f"Ошибка отправки подтверждения разбора статьи {user_id}: {e}")

    asyncio.create_task(send_reflection_ack())

    return web.json_response({
        "success": True,
        "accepted": True,
        "feedback": feedback_msg
    })

INTERCEPT_PASS_TTL_SECONDS = 5 * 60
WORK_PASS_TTL_SECONDS = 60 * 60
_INTERCEPT_PASSES: dict[tuple[int, str], float] = {}
_INTERCEPT_PASS_LIMIT_MINUTES: dict[tuple[int, str], int] = {}
_WORK_PASS_APPS = frozenset({
    "telegram",
    "tg",
    "телеграм",
    "telegrammessenger",
    "instagram",
    "инстаграм",
    "threads",
    "тредс",
})

_APP_LAUNCH_URLS = {
    "instagram": "https://www.instagram.com/",
    "инстаграм": "https://www.instagram.com/",
    "tiktok": "https://www.tiktok.com/",
    "тикток": "https://www.tiktok.com/",
    "youtube": "https://www.youtube.com/",
    "ютуб": "https://www.youtube.com/",
    "telegram": "tg://resolve",
    "tg": "tg://resolve",
    "телеграм": "tg://resolve",
    "x": "https://x.com/",
    "twitter": "https://x.com/",
    "reddit": "https://www.reddit.com/",
    "threads": "https://www.threads.net/",
    "vk": "https://vk.com/",
    "вк": "https://vk.com/",
    "facebook": "https://www.facebook.com/",
    "twitch": "https://www.twitch.tv/",
    "discord": "https://discord.com/app",
    "appstore": "https://apps.apple.com/",
    "duckduckgo": "https://duckduckgo.com/",
    "safari": "https://www.google.com/",
}

_APP_NATIVE_SCHEMES = {
    "instagram": "instagram://app",
    "инстаграм": "instagram://app",
    "tiktok": "snssdk1233://",
    "тикток": "snssdk1233://",
    "youtube": "youtube://",
    "ютуб": "youtube://",
    "telegram": "tg://resolve",
    "tg": "tg://resolve",
    "телеграм": "tg://resolve",
    "x": "twitter://",
    "twitter": "twitter://",
    "reddit": "reddit://",
    "threads": "barcelona://",
    "discord": "discord://",
    "appstore": "itms-apps://itunes.apple.com/",
    "duckduckgo": "duckduckgo://",
}

_LAZY_REASON_TOKENS = {
    "просто", "хз", "незнаю", "скучно", "посмотреть", "зайти",
    "ничего", "проверить", "тест", "test", "idk", "bored", "just",
}


def _normalize_app_key(source_app: str) -> str:
    key = re.sub(r"[^a-z0-9а-яё]+", "", (source_app or "").lower())
    return key or "default"


def _is_work_pass_app(source_app: str) -> bool:
    return _normalize_app_key(source_app) in _WORK_PASS_APPS


def _prune_expired_intercept_passes(now_ts: float | None = None) -> None:
    now_val = time.time() if now_ts is None else now_ts
    expired = [k for k, exp in _INTERCEPT_PASSES.items() if exp <= now_val]
    for key in expired:
        _INTERCEPT_PASSES.pop(key, None)
        _INTERCEPT_PASS_LIMIT_MINUTES.pop(key, None)


def _validate_purpose_reason(raw_reason: str) -> tuple[str | None, str | None]:
    cleaned = re.sub(r"\s+", " ", str(raw_reason or "")).strip()[:400]
    if len(cleaned) < 12:
        return None, "Напиши конкретную причину (минимум 12 символов), а не пару букв."
    words = re.findall(r"[A-Za-zА-Яа-яЁё0-9]{2,}", cleaned)
    if len(words) < 2:
        return None, "Опиши цель хотя бы в двух словах (например: «ответить клиенту по заказу»)."
    if len(set(re.sub(r"\s+", "", cleaned.lower()))) < 5:
        return None, "Напиши настоящую причину, а не набор повторяющихся символов."
    lowered_words = {w.lower() for w in words}
    if lowered_words.issubset(_LAZY_REASON_TOKENS):
        return None, "Отписка вроде «просто / посмотреть» не подойдёт. Напиши конкретно, зачем заходишь."
    return cleaned, None


def _lookup_app_url(source_app: str, mapping: dict[str, str]) -> str | None:
    key = _normalize_app_key(source_app)
    if key in mapping:
        return mapping[key]
    for prefix, url in mapping.items():
        if len(prefix) >= 4 and prefix in key:
            return url
    return None


def _resolve_app_launch_url(source_app: str) -> str | None:
    return _lookup_app_url(source_app, _APP_LAUNCH_URLS)


def _resolve_app_native_url(source_app: str) -> str | None:
    return _lookup_app_url(source_app, _APP_NATIVE_SCHEMES)


DAILY_VERSE_RESET_HOUR = 5


def _effective_verse_date(user: User, now_utc: datetime | None = None) -> date:
    """Логическая дата ежедневного стиха: новое число считается с 05:00 по времени пользователя."""
    local_dt = recovery_tasks.to_user_time(user, now_utc or recovery_tasks.server_now())
    return (local_dt - timedelta(hours=DAILY_VERSE_RESET_HOUR)).date()


def _daily_verse_payload(user: User, now_utc: datetime | None = None) -> dict:
    verse_date = _effective_verse_date(user, now_utc)
    return {
        "read": user.daily_verse_read_date == verse_date,
        "verse_date": verse_date.isoformat(),
        "verse_date_display": verse_date.strftime("%d.%m.%Y"),
        "jw_library_url": f"https://www.jw.org/finder?wtlocale=U&alias=daily-text&date={verse_date.isoformat()}",
    }


_TIMED_SOCIAL_APPS = {
    "instagram",
    "инстаграм",
    "x",
    "twitter",
    "tiktok",
    "тикток",
    "threads",
    "youtube",
    "ютуб",
}


def _is_timed_social_app(source_app: str) -> bool:
    key = _normalize_app_key(source_app)
    if key in _TIMED_SOCIAL_APPS:
        return True
    return any(len(prefix) >= 4 and prefix in key for prefix in _TIMED_SOCIAL_APPS)


def _session_limit_minutes(user: User, source_app: str, now_utc: datetime | None = None) -> int | None:
    """Возвращает интервал напоминания (30 мин Пн-Пт, 60 мин Сб-Вс) для целевых соцсетей."""
    if not _is_timed_social_app(source_app):
        return None
    local_dt = recovery_tasks.to_user_time(user, now_utc or recovery_tasks.server_now())
    return 30 if local_dt.weekday() < 5 else 60


async def send_app_session_alert(user_id: int, app_label: str, reason: str, minutes: int):
    """Отправляет пуш-напоминание остановиться после истечения лимита сессии в соцсети."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

    safe_app = html.escape(app_label or "соцсети")
    safe_reason = html.escape(reason or "вход по делу")
    if reason == "Пустое времяпрепровождение":
        reason_line = f"Запланированное пустое время ({minutes} мин) закончилось."
    elif reason == "Работа":
        reason_line = f"Рабочий пропуск на {minutes} мин завершён."
    else:
        reason_line = f"Ты заходил по делу: <i>«{safe_reason}»</i>."
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🛡️ Открыть стоп-экран выбора",
                    web_app=WebAppInfo(url=f"{settings.webapp_base_url.rstrip('/')}/dashboard#intercept"),
                )
            ]
        ]
    )
    try:
        await bot.send_message(
            chat_id=user_id,
            text=(
                f"⏰ <b>Прошло {minutes} мин в {safe_app}</b>\n\n"
                f"{reason_line}\n"
                "Пора остановиться, закрыть приложение и вернуться к выбору пути."
            ),
            reply_markup=keyboard,
        )
    except Exception as e:
        logger.error(f"Не удалось отправить напоминание по сессии {app_label} для {user_id}: {e}")


def _schedule_app_session_alert(user_id: int, app_label: str, reason: str, minutes: int) -> None:
    if not scheduler.running:
        return
    run_at = recovery_tasks.server_now() + timedelta(minutes=minutes)
    scheduler.add_job(
        send_app_session_alert,
        "date",
        run_date=run_at,
        args=[user_id, app_label, reason, minutes],
        id=f"app_session_alert_{user_id}",
        replace_existing=True,
    )


async def handle_api_mark_daily_verse_read(request):
    """Отмечает ежедневный стих прочитанным на текущие логические сутки (с 05:00)."""
    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp

    async with db_helper.session_factory() as session:
        user = await session.get(User, user_id)
        if not user:
            return web.json_response({"error": "User not found"}, status=404)

        verse_date = _effective_verse_date(user)
        user.daily_verse_read_date = verse_date
        user.consecutive_missed_checkins = 0
        await session.commit()
        verse_info = _daily_verse_payload(user)

    logger.info(f"PurePath daily_verse read date={verse_info['verse_date']} user={user_id}")
    return web.json_response({
        "success": True,
        "daily_verse": verse_info,
        "message": f"Ежедневный стих за {verse_info['verse_date_display']} отмечен как прочитанный!",
    })


async def handle_api_intercept_choice(request):
    """Фиксирует осознанный выбор на стоп-экране PurePath и возвращает личные планы пользователя"""
    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp

    try:
        data = await request.json()
    except (ValueError, TypeError, KeyError):
        return web.json_response({"error": "Invalid request payload"}, status=400)

    if not isinstance(data, dict):
        return web.json_response({"error": "Invalid request payload"}, status=400)

    choice = str(data.get("choice", "")).strip()
    source_app = str(data.get("source_app", "")).strip()[:64]
    if choice not in {"god", "satan_prompt", "satan_stop", "purpose", "work", "idle"}:
        return web.json_response({"error": "Invalid choice"}, status=400)

    if choice == "work" and not _is_work_pass_app(source_app):
        return web.json_response(
            {"error": "Кнопка «По работе (1 час)» доступна только для Telegram, Instagram и Threads."},
            status=400,
        )

    idle_minutes = 0
    if choice == "idle":
        idle_minutes, duration_err = idle_stats.validate_idle_duration(data.get("duration_minutes"))
        if duration_err:
            return web.json_response({"error": duration_err}, status=400)

    validated_reason = None
    if choice == "purpose":
        validated_reason, reason_err = _validate_purpose_reason(data.get("reason", ""))
        if reason_err:
            return web.json_response({"error": reason_err}, status=400)

    idle_row = None
    idle_time_data = None
    async with db_helper.session_factory() as session:
        user = await session.get(User, user_id)
        if not user:
            return web.json_response({"error": "User not found"}, status=404)

        verse_info = _daily_verse_payload(user)
        if choice in {"purpose", "work", "idle"} and not verse_info["read"]:
            return web.json_response(
                {
                    "error": (
                        f"Сначала открой JW Library и отметь ежедневный стих за {verse_info['verse_date_display']} "
                        "(новое число считается с 05:00)."
                    ),
                    "verse_required": True,
                    "daily_verse": verse_info,
                },
                status=403,
            )

        now_srv = recovery_tasks.server_now()
        if choice in {"purpose", "work"}:
            # Закрываем прошлую активную «пустую» сессию при новом пропуске, чтобы минуты не накладывались
            closed_prev = await idle_stats.close_active_idle_logs(session, user_id, now_srv=now_srv)
            if choice == "work" and closed_prev:
                await session.commit()

        if choice == "idle":
            existing_idle_logs = await idle_stats.get_user_idle_logs(session, user_id)
            allowed, block_status, block_reason, block_msg = idle_stats.check_idle_allowance(
                user, existing_idle_logs, idle_minutes, now_srv=now_srv
            )
            if not allowed:
                return web.json_response(
                    {
                        "error": block_msg,
                        "idle_blocked": True,
                        "block_reason": block_reason,
                    },
                    status=block_status,
                )

            today_local = recovery_tasks.to_user_time(user, now_srv).date()
            app_label = source_app or "PurePath"
            user.consecutive_missed_checkins = 0
            idle_row = IdleTimeLog(
                user_id=user_id,
                entry_date=today_local,
                source_app=app_label,
                started_at=now_srv,
                planned_minutes=idle_minutes,
                duration_minutes=idle_minutes,
            )
            session.add(idle_row)
            await session.commit()
            await session.refresh(idle_row)
            idle_time_data = idle_stats.build_idle_stats(
                user, await idle_stats.get_user_idle_logs(session, user_id), now_srv=now_srv
            )
        elif choice != "work":
            user.consecutive_missed_checkins = 0
            if choice == "purpose" and validated_reason:
                today_local = recovery_tasks.to_user_time(user, now_srv).date()
                app_label = source_app or "PurePath"
                session.add(
                    JournalEntry(
                        user_id=user_id,
                        entry_date=today_local,
                        content=f"🎯 Вход по делу ({app_label}): {validated_reason}"[:2000],
                    )
                )
            await session.commit()

        plans = user_plans.plans_payload(await user_plans.get_plans(session, user_id))
        if choice == "purpose":
            session_alert_minutes = _session_limit_minutes(user, source_app)
        elif choice == "work":
            session_alert_minutes = 60 if _is_timed_social_app(source_app) else None
        elif choice == "idle":
            session_alert_minutes = idle_minutes if _is_timed_social_app(source_app) else None
        else:
            session_alert_minutes = None

    if choice == "idle":
        now_ts = time.time()
        _prune_expired_intercept_passes(now_ts)
        allow_seconds = idle_minutes * 60
        expires_at = now_ts + allow_seconds
        app_key = _normalize_app_key(source_app)
        _INTERCEPT_PASSES[(user_id, app_key)] = expires_at
        if session_alert_minutes:
            _INTERCEPT_PASS_LIMIT_MINUTES[(user_id, app_key)] = session_alert_minutes
            _schedule_app_session_alert(
                user_id, source_app or "соцсети", "Пустое времяпрепровождение", session_alert_minutes
            )
        else:
            _INTERCEPT_PASS_LIMIT_MINUTES.pop((user_id, app_key), None)
        logger.info(
            f"PurePath intercept choice=idle minutes={idle_minutes} app={source_app or '-'} user={user_id}"
        )
        return web.json_response({
            "success": True,
            "choice": "idle",
            "reason": "Пустое времяпрепровождение",
            "idle_log_id": idle_row.id if idle_row else None,
            "duration_minutes": idle_minutes,
            "allow_seconds": allow_seconds,
            "pass_until": int(expires_at),
            "session_alert_minutes": session_alert_minutes,
            "launch_url": _resolve_app_launch_url(source_app),
            "native_url": _resolve_app_native_url(source_app),
            "message": f"Пропуск на {idle_minutes} мин открыт. Время запишется в статистику.",
            "plans": plans,
            "daily_verse": verse_info,
            "idle_time": idle_time_data,
        })

    if choice == "work":
        now_ts = time.time()
        _prune_expired_intercept_passes(now_ts)
        expires_at = now_ts + WORK_PASS_TTL_SECONDS
        app_key = _normalize_app_key(source_app)
        _INTERCEPT_PASSES[(user_id, app_key)] = expires_at
        if session_alert_minutes:
            _INTERCEPT_PASS_LIMIT_MINUTES[(user_id, app_key)] = session_alert_minutes
            _schedule_app_session_alert(user_id, source_app or "соцсети", "Работа", session_alert_minutes)
        else:
            _INTERCEPT_PASS_LIMIT_MINUTES.pop((user_id, app_key), None)
        logger.info(f"PurePath intercept choice=work app={source_app or '-'} user={user_id}")
        return web.json_response({
            "success": True,
            "choice": "work",
            "reason": "Работа",
            "allow_seconds": WORK_PASS_TTL_SECONDS,
            "pass_until": int(expires_at),
            "session_alert_minutes": session_alert_minutes,
            "launch_url": _resolve_app_launch_url(source_app),
            "native_url": _resolve_app_native_url(source_app),
            "message": "Пропуск по работе на 1 час открыт. Запись в журнал не сохранялась.",
            "plans": plans,
            "daily_verse": verse_info,
        })

    if choice == "purpose":
        now_ts = time.time()
        _prune_expired_intercept_passes(now_ts)
        expires_at = now_ts + INTERCEPT_PASS_TTL_SECONDS
        app_key = _normalize_app_key(source_app)
        _INTERCEPT_PASSES[(user_id, app_key)] = expires_at
        _INTERCEPT_PASS_LIMIT_MINUTES.pop((user_id, app_key), None)
        if app_key != "default":
            _INTERCEPT_PASSES[(user_id, "default")] = expires_at
            _INTERCEPT_PASS_LIMIT_MINUTES.pop((user_id, "default"), None)
        if session_alert_minutes and validated_reason:
            _schedule_app_session_alert(user_id, source_app or "соцсети", validated_reason, session_alert_minutes)
        logger.info(f"PurePath intercept choice=purpose app={source_app or '-'} user={user_id}")
        return web.json_response({
            "success": True,
            "choice": "purpose",
            "reason": validated_reason,
            "allow_seconds": INTERCEPT_PASS_TTL_SECONDS,
            "pass_until": int(expires_at),
            "session_alert_minutes": session_alert_minutes,
            "launch_url": _resolve_app_launch_url(source_app),
            "native_url": _resolve_app_native_url(source_app),
            "message": "Пропуск на 5 минут открыт. Сделай конкретное дело и не уходи в ленту.",
            "plans": plans,
            "daily_verse": verse_info,
        })

    if choice == "god":
        message = (
            "Ты выбрал верность Иегове и защитил чистоту сердца. "
            "Не возвращайся к ленте — переключись на полезное дело."
        )
    elif choice == "satan_stop":
        message = "Хорошо, что остановился прямо сейчас. Выбери духовную помощь и убери источник."
    else:
        message = "Ты ещё не сорвался. Остановись прямо сейчас — одна минута иллюзии не стоит чистой совести."

    logger.info(f"PurePath intercept choice={choice} app={source_app or '-'} user={user_id}")
    return web.json_response({
        "success": True,
        "choice": choice,
        "message": message,
        "plans": plans,
        "daily_verse": verse_info,
    })


async def handle_api_intercept_pass(request):
    """Проверяет активный 5-минутный пропуск для автоматизации Команд iOS"""
    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        query_token = (request.query.get("token") or "").strip()
        if query_token:
            verified_id = app_auth.validate_app_token(query_token, settings.bot_token)
            if verified_id and verified_id > 0:
                user_id = verified_id
                err_resp = None
    if err_resp:
        return err_resp

    now_ts = time.time()
    _prune_expired_intercept_passes(now_ts)
    source_app = (request.query.get("app") or "").strip()[:64]
    app_key = _normalize_app_key(source_app)
    expires_at = _INTERCEPT_PASSES.get((user_id, app_key), 0.0)
    matched_key = app_key
    if expires_at <= now_ts and app_key != "default":
        expires_at = _INTERCEPT_PASSES.get((user_id, "default"), 0.0)
        matched_key = "default"

    remaining = max(0, int(round(expires_at - now_ts)))
    is_allowed = remaining > 0
    headers = {}
    _apply_no_cache_headers(headers)

    fmt = (request.query.get("fmt") or "").strip().lower()
    if fmt == "timer_check":
        should_redirect = (not is_allowed) and _is_timed_social_app(source_app)
        return web.Response(
            text="REDIRECT" if should_redirect else "IGNORE",
            content_type="text/plain",
            charset="utf-8",
            headers=headers,
        )

    if fmt == "session":
        if not is_allowed:
            body_text = "BLOCK"
        elif _is_timed_social_app(source_app):
            custom_limit = _INTERCEPT_PASS_LIMIT_MINUTES.get((user_id, matched_key))
            if custom_limit is not None:
                limit_minutes = custom_limit
            else:
                async with db_helper.session_factory() as session:
                    user = await session.get(User, user_id)
                if user:
                    limit_minutes = _session_limit_minutes(user, source_app) or 30
                else:
                    limit_minutes = 30 if datetime.now().weekday() < 5 else 60
            body_text = f"ALLOW_{limit_minutes}"
        else:
            body_text = "ALLOW"
        return web.Response(
            text=body_text,
            content_type="text/plain",
            charset="utf-8",
            headers=headers,
        )

    if fmt == "text":
        return web.Response(
            text="ALLOW" if is_allowed else "BLOCK",
            content_type="text/plain",
            charset="utf-8",
            headers=headers,
        )

    return web.json_response(
        {
            "allow": is_allowed,
            "remaining_seconds": remaining,
        },
        headers=headers,
    )


async def handle_api_idle_finish(request):
    """Завершает текущую активную сессию пустого времяпрепровождения и фиксирует реальное время."""
    user_id, err_resp = extract_authenticated_user_id(request)
    if err_resp:
        return err_resp

    log_id = None
    try:
        data = await request.json()
        if isinstance(data, dict) and data.get("log_id") is not None:
            log_id = int(data["log_id"])
    except (ValueError, TypeError):
        log_id = None

    async with db_helper.session_factory() as session:
        user = await session.get(User, user_id)
        if not user:
            return web.json_response({"error": "User not found"}, status=404)

        now_srv = recovery_tasks.server_now()
        closed_rows = await idle_stats.close_active_idle_logs(
            session, user_id, now_srv=now_srv, log_id=log_id
        )
        await session.commit()
        idle_logs = await idle_stats.get_user_idle_logs(session, user_id)
        idle_time_data = idle_stats.build_idle_stats(user, idle_logs, now_srv=now_srv)

    for row in closed_rows:
        key = _normalize_app_key(row.source_app)
        _INTERCEPT_PASSES.pop((user_id, key), None)
        _INTERCEPT_PASS_LIMIT_MINUTES.pop((user_id, key), None)

    closed_minutes = sum(int(row.duration_minutes or 0) for row in closed_rows)
    return web.json_response({
        "success": True,
        "closed_count": len(closed_rows),
        "closed_minutes": closed_minutes,
        "idle_time": idle_time_data,
        "message": (
            f"Сессия завершена: зафиксировано {idle_stats.format_minutes(closed_minutes)}."
            if closed_rows
            else "Активная сессия уже завершена."
        ),
    })


def create_web_app() -> web.Application:
    """Собирает маршруты API и статику WebApp (тесты используют это же приложение)"""
    app = web.Application(middlewares=[no_cache_webapp_middleware])
    app.add_routes([
        web.get("/", handle_ping),
        web.post("/maintenance", handle_ping),
        web.get("/dashboard", handle_webapp),
        web.get("/dns/cloudflare-family.mobileconfig", handle_dns_family_mobileconfig),
        web.get("/dns/adguard-family.mobileconfig", handle_dns_family_mobileconfig),
        web.get("/shortcut/purepath.shortcut", handle_purepath_shortcut),
        web.get("/shortcut/purepath-timer.shortcut", handle_purepath_timer_shortcut),
        web.get("/shortcut/purepath-web.shortcut", handle_purepath_web_shortcut),
        web.get("/shortcut/purepath-web-timer.shortcut", handle_purepath_web_timer_shortcut),
        web.get("/webapp/manifest.webmanifest", handle_pwa_manifest),
        web.get("/webapp/sw.js", handle_service_worker),
        web.get("/api/stats", handle_api_stats),
        web.get("/api/spiritual_help", handle_api_spiritual_help),
        web.post("/api/spiritual_help", handle_api_spiritual_help),
        web.post("/api/spiritual_reflection", handle_api_spiritual_reflection),
        web.post("/api/journal", handle_api_save_journal),
        web.post("/api/recovery_task", handle_api_recovery_task),
        web.post("/api/plans", handle_api_add_plan),
        web.post("/api/plans/delete", handle_api_delete_plan),
        web.post("/api/relapse", handle_api_log_relapse),
        web.post("/api/initiate_relapse", handle_api_log_relapse),
        web.post("/api/panic", handle_api_manage_panic),
        web.post("/api/intercept_choice", handle_api_intercept_choice),
        web.post("/api/idle_time/finish", handle_api_idle_finish),
        web.post("/api/daily_verse/read", handle_api_mark_daily_verse_read),
        web.get("/api/intercept_pass", handle_api_intercept_pass),
        web.post("/api/intercept_pass", handle_api_intercept_pass),
        web.post("/api/accept_covenant", handle_api_accept_covenant)
    ])
    
    # Раздача статики стилей и скриптов WebApp
    webapp_path = os.path.join(os.path.dirname(__file__), "webapp")
    # Раздаем файлы в корне webapp (style.css, index.html) и вложенные папки js/
    app.router.add_static('/webapp', path=webapp_path, name='webapp', show_index=False)
    return app

async def start_web_server():
    app = create_web_app()
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info(f"Встроенный веб-сервер и API запущены на порту {port}")

# --- ОСНОВНОЙ ЗАПУСК ---

async def main():
    # Проверяем, нужно ли выполнить автоматический перенос базы данных
    old_db = os.getenv("OLD_DATABASE_URL")
    new_db = os.getenv("NEW_DATABASE_URL")
    if old_db and new_db:
        logger.info("Обнаружены переменные OLD_DATABASE_URL и NEW_DATABASE_URL. Запуск автоматической миграции...")
        try:
            import migrate_on_server
            await migrate_on_server.main()
        except Exception as e:
            logger.error(f"Ошибка во время автоматического переноса базы: {e}")

    # Запускаем фоновый веб-сервер (нужен для healthcheck Render и работы WebApp)
    asyncio.create_task(start_web_server())

    if settings.bot_paused:
        logger.warning("⏸️ Бот остановлен (settings.bot_paused=True). Планировщик и polling отключены.")
        await db_helper.init_db()
        try:
            await asyncio.Event().wait()
        except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
            logger.info("Остановленный процесс бота завершает работу.")
        finally:
            await db_helper.dispose()
        return

    # Подключаем роутеры
    dp.include_router(common_router)
    dp.include_router(tracker_router)
    dp.include_router(checkin_router)
    dp.include_router(panic_router)
    dp.include_router(journal_router)
    dp.include_router(recovery_router)
    
    # Регистрируем события запуска и остановки
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)
    
    # Запуск поллинга
    try:
        await dp.start_polling(bot)
    except Exception as e:
        logger.critical(f"Критическая ошибка работы бота: {e}")

if __name__ == "__main__":
    # Установка корректного event loop для Windows
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот остановлен пользователем.")