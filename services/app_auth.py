import hashlib
import hmac
import time


APP_TOKEN_VERSION = "pp1"
APP_TOKEN_MAX_AGE_SECONDS = 365 * 24 * 60 * 60
APP_TOKEN_CLOCK_SKEW_SECONDS = 60


def _derive_signing_key(bot_token: str) -> bytes:
    return hmac.new(b"PurePathAppToken", bot_token.encode("utf-8"), hashlib.sha256).digest()


def generate_app_token(user_id: int, bot_token: str, issued_at: int | None = None) -> str:
    """Создаёт HMAC-подписанный токен для доступа мобильного приложения PurePath к API пользователя."""
    if user_id <= 0:
        raise ValueError("user_id must be positive")
    if not bot_token:
        raise ValueError("bot_token is required")

    ts = int(time.time()) if issued_at is None else int(issued_at)
    payload = f"{APP_TOKEN_VERSION}:{user_id}:{ts}".encode("utf-8")
    sig = hmac.new(_derive_signing_key(bot_token), payload, hashlib.sha256).hexdigest()[:32]
    return f"{APP_TOKEN_VERSION}.{user_id}.{ts}.{sig}"


def validate_app_token(token: str | None, bot_token: str, now: float | None = None) -> int | None:
    """
    Проверяет токен приложения PurePath.
    Возвращает user_id (> 0) при валидной и не просроченной подписи, либо None.
    """
    if not token or not bot_token:
        return None

    parts = token.strip().split(".")
    if len(parts) != 4:
        return None

    version, user_raw, ts_raw, provided_sig = parts
    if version != APP_TOKEN_VERSION or len(provided_sig) != 32:
        return None

    try:
        user_id = int(user_raw)
        issued_at = int(ts_raw)
    except (ValueError, TypeError):
        return None

    if user_id <= 0 or issued_at <= 0:
        return None

    current_time = time.time() if now is None else float(now)
    if issued_at > current_time + APP_TOKEN_CLOCK_SKEW_SECONDS:
        return None
    if current_time - issued_at > APP_TOKEN_MAX_AGE_SECONDS:
        return None

    payload = f"{APP_TOKEN_VERSION}:{user_id}:{issued_at}".encode("utf-8")
    expected_sig = hmac.new(_derive_signing_key(bot_token), payload, hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(expected_sig, provided_sig):
        return None

    return user_id
