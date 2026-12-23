"""Локальные проверки выбора цели и интеграции ROS без обращения к роботу."""
import math
import os
from pathlib import Path
import subprocess
import sys

import pytest
from g1_face_rec_interfaces.msg import Face, FaceArray

# Системный pytest в Ubuntu 22.04 не поддерживает pythonpath в pytest.ini.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src" / "main_logic" / "scripts"))
from tracking import RECTOR, direction, select_face


def test_face_selection() -> None:
    """
    Вход: нет.
    Выход: None.
    Проверяет выбор по имени, неоднозначность фамилии и отсутствие нужного человека.
    """
    rector = Face(identity=RECTOR, is_known=True)
    other = Face(identity='Другой Ливанов', is_known=True)
    frame = FaceArray(faces=[rector, other])
    assert select_face(frame, 'ректор') == rector
    assert select_face(frame, 'Ливанов') is None
    assert select_face(frame, 'Громовой') is None
    assert select_face(FaceArray(faces=[Face(), Face()]), '') is None


@pytest.mark.parametrize('angle', [-0.4, 0.0, 0.4])
def test_face_ray(angle: float) -> None:
    """
    Вход: angle (float) — азимут в радианах.
    Выход: None.
    Проверяет направление, время съёмки, отклонение старых и будущих кадров.
    """
    frame = FaceArray(faces=[Face(azimuth_rad=angle)])
    frame.header.stamp.sec = 2
    point = direction(frame, '', 2_100_000_000, 0.0)
    assert point.header.stamp == frame.header.stamp
    assert point.header.frame_id == 'base_link'
    assert point.point.x == pytest.approx(2 * math.cos(angle))
    assert point.point.y == pytest.approx(2 * math.sin(angle))
    assert direction(frame, '', 2_400_000_000, 0.0) is None
    assert direction(frame, '', 1_990_000_000, 0.0) is None


def test_dialogue() -> None:
    """
    Вход: нет.
    Выход: None.
    Запускает сценарии в отдельном домене ROS с имитацией устройств.
    """
    root = Path(__file__).resolve().parent
    subprocess.run(['./demo.sh', '--test'], cwd=root, check=True,
                   env=dict(os.environ, DEMO_DOMAIN='126'))
