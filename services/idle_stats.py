"""Учёт и аналитика времени пустого времяпрепровождения (прокрастинации)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import IdleTimeLog, User
from services import recovery_tasks

IDLE_DURATION_CHOICES = (8, 12)
DEFAULT_IDLE_MINUTES = 12
IDLE_DAILY_LIMIT_MINUTES = 20
IDLE_DAILY_MAX_SESSIONS = 2
IDLE_COOLDOWN_MINUTES = 120
IDLE_NIGHT_START_HOUR = 22
IDLE_NIGHT_END_HOUR = 8
IDLE_DAY_RESET_HOUR = 5

_MONTH_NAMES_RU = (
    "",
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
)
_WEEKDAY_SHORT_RU = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")


def validate_idle_duration(raw_minutes) -> tuple[int, Optional[str]]:
    """Проверяет выбранный лимит пустого времяпрепровождения (8 или 12 мин)."""
    if raw_minutes is None or raw_minutes == "":
        return DEFAULT_IDLE_MINUTES, None
    if isinstance(raw_minutes, bool):
        return 0, "Допустимые интервалы: 8 или 12 мин."
    try:
        minutes = int(raw_minutes)
    except (TypeError, ValueError):
        return 0, "Выбери длительность из предложенных вариантов: 8 или 12 мин."
    if minutes not in IDLE_DURATION_CHOICES:
        return 0, "Допустимые интервалы: 8 или 12 мин."
    return minutes, None


def _logical_idle_date(user: Optional[User], moment_srv: datetime) -> date:
    """Логическая дата пустого времяпрепровождения с ночным сбросом в 05:00 по времени пользователя."""
    local_dt = recovery_tasks.to_user_time(user, moment_srv) if user is not None else moment_srv
    return (local_dt - timedelta(hours=IDLE_DAY_RESET_HOUR)).date()


def check_idle_allowance(
    user: User,
    logs: Iterable[IdleTimeLog],
    requested_minutes: int,
    now_srv: Optional[datetime] = None,
) -> tuple[bool, int, Optional[str], Optional[str]]:
    """Проверяет ночной замок, паузу между сессиями и дневной лимит пустого времяпрепровождения."""
    now_val = now_srv or recovery_tasks.server_now()
    local_now = recovery_tasks.to_user_time(user, now_val)

    if local_now.hour >= IDLE_NIGHT_START_HOUR or local_now.hour < IDLE_NIGHT_END_HOUR:
        return (
            False,
            403,
            "night",
            "Сейчас ночное время — этот режим закрыт до утра.",
        )

    rows = list(logs)
    for row in rows:
        if row.ended_at is None and now_val < _log_end_deadline(row):
            return (
                False,
                429,
                "cooldown",
                "Сейчас уже идёт активная сессия. Сначала заверши её и сделай паузу.",
            )
        finished_at = row.ended_at if row.ended_at is not None else _log_end_deadline(row)
        cooldown_until = finished_at + timedelta(minutes=IDLE_COOLDOWN_MINUTES)
        if now_val < cooldown_until:
            return (
                False,
                429,
                "cooldown",
                "Слишком рано для нового захода. Сделай перерыв.",
            )

    logical_today = _logical_idle_date(user, now_val)
    today_rows = [r for r in rows if _logical_idle_date(user, r.started_at) == logical_today]
    used_sessions = len(today_rows)
    used_minutes = sum(effective_minutes(r, now_val) for r in today_rows)

    if used_sessions >= IDLE_DAILY_MAX_SESSIONS or used_minutes >= IDLE_DAILY_LIMIT_MINUTES:
        return (
            False,
            429,
            "daily_limit",
            "На сегодня лимит этого режима уже исчерпан. Откроется завтра.",
        )

    remaining = IDLE_DAILY_LIMIT_MINUTES - used_minutes
    if requested_minutes > remaining:
        if remaining >= min(IDLE_DURATION_CHOICES):
            return (
                False,
                429,
                "daily_limit",
                "Столько времени сегодня уже недоступно — попробуй меньший интервал.",
            )
        return (
            False,
            429,
            "daily_limit",
            "На сегодня лимит этого режима уже исчерпан. Откроется завтра.",
        )

    return True, 200, None, None


def _ru_plural(n: int, one: str, few: str, many: str) -> str:
    val = abs(int(n))
    mod100 = val % 100
    mod10 = val % 10
    if 11 <= mod100 <= 14:
        return many
    if mod10 == 1:
        return one
    if 2 <= mod10 <= 4:
        return few
    return many


def build_weekly_opportunity_quote(minutes_7d: int) -> Optional[str]:
    """Возвращает 7-дневную цитату о том, на что хватило бы потраченного впустую времени."""
    mins = max(0, int(minutes_7d or 0))
    if mins <= 0:
        return None
    formatted = format_minutes(mins)
    pages = max(1, round(mins / 2))
    chapters = max(1, round(mins / 5))
    workouts = max(2, mins // 40)
    long_workouts = max(2, mins // 45)
    focus_blocks = max(2, mins // 25)

    if mins < 20:
        ch_word = _ru_plural(chapters, "главу", "главы", "глав")
        return (
            f"За эти {formatted} за 7 дней ты мог бы спокойно прочитать {chapters} {ch_word} Библии "
            "или сделать разминку и прогуляться без телефона."
        )
    if mins < 45:
        ch_word = _ru_plural(chapters, "главу", "главы", "глав")
        return (
            f"За эти {formatted} за 7 дней ты мог бы прочитать ~{pages} стр. книги, "
            f"разобрать {chapters} {ch_word} Писания или провести полноценную разминку."
        )
    if mins < 90:
        return (
            f"За эти {formatted} за 7 дней ты мог бы провести одну полноценную тренировку, "
            f"прочитать ~{pages} стр. книги или выспаться почти на час дольше."
        )
    if mins < 180:
        w_word = _ru_plural(workouts, "тренировку", "тренировки", "тренировок")
        f_word = _ru_plural(
            focus_blocks,
            "глубокую рабочую сессию",
            "глубокие рабочие сессии",
            "глубоких рабочих сессий",
        )
        return (
            f"За эти {formatted} за 7 дней ты мог бы сделать {workouts} {w_word}, "
            f"прочитать ~{pages} стр. книги или закрыть {focus_blocks} {f_word}."
        )
    if mins < 360:
        w_word = _ru_plural(
            long_workouts,
            "полноценную тренировку",
            "полноценные тренировки",
            "полноценных тренировок",
        )
        return (
            f"За эти {formatted} за 7 дней ты мог бы осилить небольшую книгу (~{pages} стр.), "
            f"сделать {long_workouts} {w_word} или освободить целый вечер для важных дел и отдыха."
        )
    w_word = _ru_plural(long_workouts, "тренировку", "тренировки", "тренировок")
    return (
        f"За эти {formatted} за 7 дней ты мог бы прочитать целую книгу (~{pages} стр.), "
        f"сделать {long_workouts} {w_word} и ещё сохранить свободный вечер для сна, духовных целей и живого общения."
    )


def format_minutes(total_minutes: int) -> str:
    """Форматирует длительность в человекочитаемый вид («45 мин», «1 ч 20 мин»)."""
    mins = max(0, int(total_minutes or 0))
    hours, rem = divmod(mins, 60)
    if hours > 0 and rem > 0:
        return f"{hours} ч {rem} мин"
    if hours > 0:
        return f"{hours} ч"
    return f"{rem} мин"


def _log_end_deadline(log: IdleTimeLog) -> datetime:
    planned = max(1, int(log.planned_minutes or DEFAULT_IDLE_MINUTES))
    return log.started_at + timedelta(minutes=planned)


def _elapsed_capped_minutes(log: IdleTimeLog, now_srv: datetime) -> int:
    planned = max(1, int(log.planned_minutes or DEFAULT_IDLE_MINUTES))
    seconds = max(0.0, (now_srv - log.started_at).total_seconds())
    return min(planned, max(1, int(round(seconds / 60.0))))


def effective_minutes(log: IdleTimeLog, now_srv: datetime) -> int:
    """Возвращает учтённые минуты: зафиксированные для завершённой сессии или текущие прошедшие для активной."""
    if log.ended_at is not None:
        return max(0, int(log.duration_minutes or 0))
    if now_srv >= _log_end_deadline(log):
        return max(0, int(log.duration_minutes or log.planned_minutes or 0))
    return _elapsed_capped_minutes(log, now_srv)


def _summarize(logs: Iterable[IdleTimeLog], now_srv: datetime) -> dict:
    rows = list(logs)
    total_min = sum(effective_minutes(item, now_srv) for item in rows)
    return {
        "minutes": total_min,
        "sessions": len(rows),
        "formatted": format_minutes(total_min),
    }


def _aggregate_by_app(logs: Iterable[IdleTimeLog], now_srv: datetime) -> list[dict]:
    totals: dict[str, list[int]] = {}
    for item in logs:
        label = (item.source_app or "PurePath").strip() or "PurePath"
        bucket = totals.setdefault(label, [0, 0])
        bucket[0] += effective_minutes(item, now_srv)
        bucket[1] += 1
    ordered = sorted(totals.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0].lower()))
    return [
        {
            "app": app,
            "minutes": mins,
            "sessions": count,
            "formatted": format_minutes(mins),
        }
        for app, (mins, count) in ordered
    ]


def _month_shift(anchor: date, back_months: int) -> tuple[int, int]:
    total_months = anchor.year * 12 + (anchor.month - 1) - back_months
    year, month_zero = divmod(total_months, 12)
    return year, month_zero + 1


def build_idle_stats(
    user: Optional[User],
    logs: Iterable[IdleTimeLog],
    now_srv: Optional[datetime] = None,
) -> dict:
    """Собирает сводку по пустому времяпрепровождению: периоды, дни, недели, месяцы и приложения."""
    now_val = now_srv or recovery_tasks.server_now()
    if user is not None:
        today_local = recovery_tasks.to_user_time(user, now_val).date()
    else:
        today_local = now_val.date()

    rows = list(logs)
    week_start = today_local - timedelta(days=6)
    prev_week_start = today_local - timedelta(days=13)
    prev_week_end = today_local - timedelta(days=7)
    month_start = today_local - timedelta(days=29)

    today_rows = [item for item in rows if item.entry_date == today_local]
    week_rows = [item for item in rows if week_start <= item.entry_date <= today_local]
    prev_week_rows = [item for item in rows if prev_week_start <= item.entry_date <= prev_week_end]
    month_rows = [item for item in rows if month_start <= item.entry_date <= today_local]

    daily_7d = []
    for offset in range(7):
        day = today_local - timedelta(days=offset)
        day_rows = [item for item in week_rows if item.entry_date == day]
        mins = sum(effective_minutes(item, now_val) for item in day_rows)
        if offset == 0:
            label = "Сегодня"
        elif offset == 1:
            label = "Вчера"
        else:
            label = f"{_WEEKDAY_SHORT_RU[day.weekday()]} {day.strftime('%d.%m')}"
        daily_7d.append({
            "date": day.isoformat(),
            "label": label,
            "minutes": mins,
            "sessions": len(day_rows),
            "formatted": format_minutes(mins),
        })

    current_monday = today_local - timedelta(days=today_local.weekday())
    weekly_4w = []
    for w_idx in range(4):
        w_start = current_monday - timedelta(days=7 * w_idx)
        w_end = w_start + timedelta(days=6)
        w_rows = [item for item in rows if w_start <= item.entry_date <= w_end]
        mins = sum(effective_minutes(item, now_val) for item in w_rows)
        if w_idx == 0:
            label = "Эта неделя"
        elif w_idx == 1:
            label = "Прошлая нед."
        else:
            label = f"{w_start.strftime('%d.%m')}–{w_end.strftime('%d.%m')}"
        weekly_4w.append({
            "label": label,
            "minutes": mins,
            "sessions": len(w_rows),
            "formatted": format_minutes(mins),
        })

    monthly_6m = []
    for m_idx in range(6):
        year, month = _month_shift(today_local, m_idx)
        m_rows = [item for item in rows if item.entry_date.year == year and item.entry_date.month == month]
        if not m_rows and m_idx > 0:
            continue
        mins = sum(effective_minutes(item, now_val) for item in m_rows)
        monthly_6m.append({
            "label": f"{_MONTH_NAMES_RU[month]} {year}",
            "minutes": mins,
            "sessions": len(m_rows),
            "formatted": format_minutes(mins),
        })

    active_session = None
    active_candidates = [
        item for item in rows if item.ended_at is None and now_val < _log_end_deadline(item)
    ]
    if active_candidates:
        latest = max(active_candidates, key=lambda item: (item.started_at, item.id or 0))
        deadline = _log_end_deadline(latest)
        remaining_sec = max(1, int((deadline - now_val).total_seconds()))
        active_session = {
            "id": latest.id,
            "source_app": latest.source_app or "PurePath",
            "planned_minutes": int(latest.planned_minutes or DEFAULT_IDLE_MINUTES),
            "elapsed_minutes": _elapsed_capped_minutes(latest, now_val),
            "remaining_seconds": remaining_sec,
        }

    week_summary = _summarize(week_rows, now_val)
    return {
        "periods": {
            "today": _summarize(today_rows, now_val),
            "week": week_summary,
            "prev_week": _summarize(prev_week_rows, now_val),
            "month": _summarize(month_rows, now_val),
            "all_time": _summarize(rows, now_val),
        },
        "by_app": {
            "today": _aggregate_by_app(today_rows, now_val),
            "week": _aggregate_by_app(week_rows, now_val),
            "month": _aggregate_by_app(month_rows, now_val),
            "all_time": _aggregate_by_app(rows, now_val),
        },
        "daily_7d": daily_7d,
        "weekly_4w": weekly_4w,
        "monthly_6m": monthly_6m,
        "weekly_opportunity_quote": build_weekly_opportunity_quote(week_summary["minutes"]),
        "active_session": active_session,
    }


async def get_user_idle_logs(session: AsyncSession, user_id: int) -> list[IdleTimeLog]:
    """Загружает все записи пустого времяпрепровождения пользователя."""
    res = await session.execute(
        select(IdleTimeLog)
        .where(IdleTimeLog.user_id == user_id)
        .order_by(IdleTimeLog.started_at.desc(), IdleTimeLog.id.desc())
    )
    return list(res.scalars().all())


async def close_active_idle_logs(
    session: AsyncSession,
    user_id: int,
    now_srv: Optional[datetime] = None,
    log_id: Optional[int] = None,
) -> list[IdleTimeLog]:
    """Закрывает открытые сессии пустого времяпрепровождения и фиксирует реальное время."""
    now_val = now_srv or recovery_tasks.server_now()
    query = select(IdleTimeLog).where(
        IdleTimeLog.user_id == user_id,
        IdleTimeLog.ended_at.is_(None),
    )
    if log_id is not None:
        query = query.where(IdleTimeLog.id == log_id)
    res = await session.execute(query)
    open_rows = list(res.scalars().all())
    for row in open_rows:
        deadline = _log_end_deadline(row)
        if now_val >= deadline:
            row.ended_at = deadline
            row.duration_minutes = max(1, int(row.planned_minutes or row.duration_minutes or 1))
        else:
            row.ended_at = now_val
            row.duration_minutes = _elapsed_capped_minutes(row, now_val)
    return open_rows
