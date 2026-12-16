"""Интеграционная проверка собранных нод в отдельном домене ROS."""

from pathlib import Path
import subprocess
import time

import pytest
import rclpy
from rclpy.action.graph import get_action_names_and_types
from std_msgs.msg import Bool, String


def wait_for_log(path: Path, expected: str, count: int = 1) -> None:
    """
    Вход: path (Path) — лог, expected (str) — событие, count (int) — число событий.
    Выход: None.
    Ждёт событие до десяти секунд, при сбое показывает лог.
    """
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if path.read_text().count(expected) >= count:
            return
        time.sleep(0.05)
    raise AssertionError(f'Не дождались {expected}: {path.read_text()}')


def test_dialogue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Вход: tmp_path (Path) — папка логов, monkeypatch (pytest.MonkeyPatch) — окружение.
    Выход: None.
    Проверяет жесты, повороты, остановку и сообщения об отказах.
    """
    monkeypatch.setenv('ROS_DOMAIN_ID', '126')
    monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
    binary = Path('install/main_logic/lib/main_logic')
    logic = tmp_path / 'main_logic'
    arm = tmp_path / 'mock_arm'
    cv = tmp_path / 'mock_cv'
    loco = tmp_path / 'mock_loco'
    processes = []
    rclpy.init()
    node = rclpy.create_node('mock_dialogue')
    try:
        for log in (arm, logic, cv, loco):
            with log.open('w') as stream:
                processes.append(subprocess.Popen(
                    [binary / log.name], stdout=stream, stderr=subprocess.STDOUT,
                ))
        command = node.create_publisher(String, 'duplex/command_received', 10)
        hand = node.create_publisher(Bool, 'mock/hand_extended', 10)
        error = node.create_publisher(String, 'duplex/error', 10)
        scene = node.create_publisher(String, 'mock/scene', 10)
        refusals = []
        node.create_subscription(String, 'main/refusal', refusals.append, 10)
        wait_for_log(logic, 'ArmControl и LocoTracker готовы')
        wait_for_log(loco, 'Цель 45°')
        # У тестовой ноды свой граф ROS. Она может обнаружить сервер позже MainLogic.
        action = '/arm_control/execute_motion'
        publishers = (command, hand, error, scene)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            actions = dict(get_action_names_and_types(node))
            if action in actions and all(p.get_subscription_count() for p in publishers):
                break
            rclpy.spin_once(node, timeout_sec=0.1)
        else:
            pytest.fail(f'Не все соединения ROS готовы. Действия: {actions}\n{logic.read_text()}')
        assert actions[action] == ['g1_interfaces/action/ExecuteMotion']

        command.publish(String(data='wave'))
        wait_for_log(arm, 'Машу рукой')
        command.publish(String(data='handshake'))
        wait_for_log(logic, 'пропускаю handshake')
        wait_for_log(logic, 'Выполнено: wave_under_head')
        wait_for_log(logic, 'IDLE', 2)

        command.publish(String(data='handshake'))
        wait_for_log(arm, 'Жду руку')
        hand.publish(Bool(data=True))
        wait_for_log(logic, 'Выполнено: handshake')
        wait_for_log(logic, 'IDLE', 3)

        command.publish(String(data='handshake'))
        wait_for_log(logic, 'Рука не обнаружена')
        wait_for_log(logic, 'IDLE', 4)

        command.publish(String(data='handshake'))
        wait_for_log(arm, 'Жду руку', 3)
        error.publish(String(data='Ошибка Duplex'))
        wait_for_log(logic, 'Жест отменён')
        wait_for_log(logic, 'IDLE', 5)

        command.publish(String(data='turn'))
        wait_for_log(loco, 'Шаг влево', 3)
        wait_for_log(logic, 'Повернулся к собеседнику')
        wait_for_log(logic, 'IDLE', 6)

        scene.publish(String(data='right'))
        wait_for_log(loco, 'Цель -45°')
        command.publish(String(data='turn'))
        wait_for_log(loco, 'Шаг вправо')
        command.publish(String(data='stop'))
        wait_for_log(loco, 'Разворот остановлен')
        wait_for_log(logic, 'IDLE', 7)

        command.publish(String(data='talk'))
        wait_for_log(arm, 'Раскрываю ладонь')
        wait_for_log(arm, 'Опускаю кисть')
        command.publish(String(data='end_talk'))
        wait_for_log(logic, 'IDLE', 8)

        command.publish(String(data='talk'))
        wait_for_log(arm, 'Раскрываю ладонь', 2)
        command.publish(String(data='stop'))
        wait_for_log(logic, 'Жест отменён', 3)
        wait_for_log(logic, 'IDLE', 9)

        scene.publish(String(data='lost'))
        wait_for_log(cv, 'Камера: lost')
        command.publish(String(data='turn'))
        wait_for_log(logic, 'Нет координат собеседника')
        wait_for_log(logic, 'IDLE', 10)

        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.3)
        reasons = [message.data.split('Причина: ')[-1] for message in refusals]
        assert reasons == [
            'Рука не обнаружена', 'Ошибка Duplex', 'получена команда остановки',
            'получена команда остановки', 'Нет координат собеседника',
        ]
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
        for process in processes:
            process.terminate()
        for process in processes:
            process.wait(timeout=5)
