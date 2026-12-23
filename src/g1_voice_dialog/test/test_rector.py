"""Replay FaceRec flags using the time of receipt in a single conversation."""
from unittest.mock import Mock

import pytest

from g1_voice_dialog.bridge import Dialogue

APPEARED = "В кадре появился ректор МФТИ."
LEFT = "Ректор МФТИ больше не виден в кадре."
RETURNED = "Ректор МФТИ снова появился в кадре."


@pytest.mark.parametrize("duration", [0.081, 0.485, 0.5, 0.655, 1.5, 1.999])
def test_short_misses_do_not_repeat_the_greeting(duration):
    session = Dialogue(Mock())
    session.observe_rector(True, 0)
    assert session.next_notice() == APPEARED
    for now in (1, 1 + duration / 2, 1 + duration):
        session.observe_rector(False, now)
    session.observe_rector(True, 1 + duration)
    session.observe_rector(True, 2 + duration)
    assert session.next_notice() is None


def test_two_seconds_of_negative_observations_then_return():
    session = Dialogue(Mock())
    session.observe_rector(False, 0)
    session.observe_rector(True, 1)
    session.observe_rector(True, 2)
    assert session.next_notice() == APPEARED
    for now in (3, 3.5, 4, 4.999):
        session.observe_rector(False, now)
    assert session.next_notice() is None
    session.observe_rector(False, 5)
    assert session.next_notice() == LEFT
    for now in (5.5, 6):
        session.observe_rector(False, now)
    session.observe_rector(True, 6.1)
    for i in range(6000):
        session.observe_rector(True, 6.2 + i / 10)
    assert session.next_notice() == RETURNED
    assert session.next_notice() is None


def test_a_gap_in_the_stream_cannot_confirm_absence():
    session = Dialogue(Mock())
    session.observe_rector(True, 0)
    assert session.next_notice() == APPEARED
    # Lose the stream during a pending absence. Even a fresh false after
    # reconnect is only the first observation of a new interval.
    for now in (1, 1.5, 2.5, 12, 12.5, 13.5):
        session.observe_rector(False, now)
    assert session.next_notice() is None
    session.observe_rector(True, 13.6)
    session.observe_rector(False, 14)
    session.observe_rector(False, 15)
    assert session.next_notice() is None
    session.observe_rector(False, 16)
    assert session.next_notice() == LEFT


def test_retry_if_notice_queue_full_and_ignore_closed_session():
    session = Dialogue(Mock())
    for i in range(session.notices.maxsize):
        session.notify(str(i), "Ищу цель.")
    session.observe_rector(True, 0)
    assert session.next_notice() == "Ищу цель."
    session.observe_rector(True, 0.1)
    for _ in range(session.notices.maxsize - 1):
        assert session.next_notice() == "Ищу цель."
    assert session.next_notice() == APPEARED
    session.finish("end_dialog")
    for now in (1, 2, 3):
        session.observe_rector(False, now)
    assert session.next_notice() is None
