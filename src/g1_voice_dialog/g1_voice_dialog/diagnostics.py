"""Безопасные описания ошибок VoiceDialog для журнала ROS."""
import re
import ssl
import websocket

CODES = frozenset({
    "server_error", "rate_limit_exceeded", "invalid_request_error", "invalid_api_key",
    "insufficient_quota", "model_not_found", "content_filter", "authentication_error",
    "permission_denied", "invalid_value", "invalid_model", "max_output_tokens",
    "session_expired", "unsupported_parameter", "invalid_request", "timeout",
})


def safe_code(value):
    """
    Вход: value (object) — код из внешнего сообщения.
    Выход: str — известный код или unknown.
    Исключает произвольный текст сервера.
    """
    return value if isinstance(value, str) and value in CODES else "unknown"


def redact(text, secrets):
    """
    Вход: text (str) — строка, secrets (tuple) — значения профиля.
    Выход: str — одна строка без реквизитов доступа.
    Удаляет известные секреты и распространённые формы ключей.
    """
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    text = re.sub(r"(?i)(?:sk-|KGAT_|Bearer\s+)\S+|(?:password|api_key)\s*[:=]\s*\S+", "***", text)
    return " ".join(text.split())[:1200]


def explain(exc):
    """
    Вход: exc (Exception) — ошибка соединения или аудио.
    Выход: str — этап и безопасная причина.
    Не передаёт тело HTTP-ответа, URL или заголовки в журнал.
    """
    stage = getattr(exc, "live_stage", "обмен Live")
    reason = type(exc).__name__
    if isinstance(exc, websocket.WebSocketBadStatusException):
        reason += f" HTTP {exc.status_code}"
    elif isinstance(exc, ConnectionRefusedError):
        reason += " — соединение отклонено прокси"
    elif isinstance(exc, ssl.SSLError):
        reason += " — ошибка TLS"
    elif isinstance(exc, (TimeoutError, websocket.WebSocketTimeoutException)):
        reason += " — истекло время ожидания"
    elif isinstance(exc, RuntimeError):
        message = str(exc)
        if message.startswith(("Live: ", "Ошибка Live API: ")):
            reason += " — API " + safe_code(message.split(": ", 1)[1])
        elif message in ("12 секунд без сигнала USB", "Сервер подтвердил другую модель",
                         "Сеанс завершился до подтверждения запуска", "Ошибка захвата микрофона"):
            stage = "микрофон" if "USB" in message or "микрофон" in message else stage
            reason += " — " + message
        elif re.fullmatch(r"Динамик G1 вернул код -?\d+", message):
            stage = "динамик"
            reason += " — " + message
    return f"{stage} | {reason}"
