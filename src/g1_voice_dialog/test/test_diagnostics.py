"""Изоляция секретов и проверка событий журнала VoiceDialog."""
from unittest.mock import Mock

from g1_voice_dialog.bridge import Dialogue
from g1_voice_dialog.diagnostics import explain
from g1_voice_dialog.tools import LiveTools


def test_trace(monkeypatch):
    """
    Вход: monkeypatch (pytest.MonkeyPatch) — временное окружение.
    Выход: None.
    Проверяет сборку фразы и скрытие пароля, разбитого между сообщениями.
    """
    monkeypatch.setenv("G1_LOG_TRANSCRIPTS", "1")
    session = Dialogue(Mock())
    session.secrets = ("private-password",)
    tools = LiveTools(session)
    for part in ("Дай ", "руку private-", "password sk-test"):
        tools.event({"type": "session.input_transcript.delta", "delta": part}, 1)
    tools.flush_text()
    log = session.node.get_logger().info
    log.assert_called_once()
    assert log.call_args.args[0].endswith("Дай руку *** ***")


def test_safe_errors():
    """
    Вход: нет.
    Выход: None.
    Проверяет диагностические коды без копирования текста сервера.
    """
    assert "rate_limit_exceeded" in explain(RuntimeError("Live: rate_limit_exceeded"))
    assert "private" not in explain(RuntimeError("Live: private"))
    assert "private" not in explain(TimeoutError("private"))
    assert "микрофон" in explain(RuntimeError("12 секунд без сигнала USB"))
