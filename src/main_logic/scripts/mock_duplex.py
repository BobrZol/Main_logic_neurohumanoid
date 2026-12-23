#!/usr/bin/env python3
"""Пульт использует настоящий ROS-клиент VoiceDialog вместо микрофона и сети."""
import select
import sys
from time import monotonic

import rclpy
from rclpy.action import ActionClient
from g1_interfaces.action import ExecuteMotion
from rclpy.executors import ExternalShutdownException
from std_msgs.msg import Bool, String
from std_srvs.srv import Trigger

from g1_voice_dialog.node import VoiceDialog
from loco_tracker_msgs.msg import LocoStatus
from g1_voice_dialog_interfaces.msg import DialogEvent


def main() -> None:
    """
    Вход: нет. Команды вводятся в терминале.
    Выход: None.
    Создаёт локальный сеанс VoiceDialog без подключения к звуку и внешним API.
    """
    rclpy.init()
    node = VoiceDialog()
    arm = ActionClient(node, ExecuteMotion, '/arm_control/execute_motion')
    scene = node.create_publisher(String, 'mock/scene', 10)
    hand = node.create_publisher(Bool, 'mock/hand_extended', 10)
    talk = node.create_publisher(Bool, 'mock/talk', 10)
    stop = node.create_client(Trigger, 'main_logic/stop')
    commands = {
        '1': ('handshake', {}),
        '2': ('handshake', {}),
        '5': ('start_tracking', {}),
        's': ('stop_tracking', {}),
        '?': ('tracking_status', {}),
    }
    pending = []
    try:
        deadline = monotonic() + 30
        statuses = []
        subscription = node.create_subscription(LocoStatus, 'loco/status', statuses.append, 1)
        while True:
            if (statuses and node.events.get_subscription_count() and node.logic.actions.server_is_ready()
                    and node.logic.status.service_is_ready() and stop.service_is_ready()
                    and arm.server_is_ready()):
                break
            if monotonic() >= deadline:
                raise RuntimeError('Не найдены интерфейсы MainLogic')
            rclpy.spin_once(node, timeout_sec=0.1)
        node.destroy_subscription(subscription)
        session = node.open_dialog()
        while node.current is None:
            rclpy.spin_once(node, timeout_sec=0.1)
        print('1 — приветствие с рукопожатием, 2 — рукопожатие вперёд, 3 — только сигнал ладони, 4 — ошибка')
        print('5 — сопровождение, s — закончить сопровождение, ? — статус')
        print('6 / 7 — начать / завершить лёгкие жесты, 8 — прервать с отказом')
        print('l / r / x — лицо слева / справа / потеряно, q — выход', flush=True)
        while rclpy.ok():
            rclpy.spin_once(node, timeout_sec=0.04)
            for future in pending.copy():
                if future.done():
                    print(future.result(), flush=True)
                    pending.remove(future)
            notice = session.next_notice()
            if notice:
                print('Кекс:', notice, flush=True)
            if not select.select([sys.stdin], [], [], 0)[0]:
                continue
            line = sys.stdin.readline()
            key = line.strip()
            if not line or key == 'q':
                break
            if key in commands:
                if key in ('1', '2', '5'):
                    talk.publish(Bool(data=False))
                pending.append(session.request(*commands[key]))
            elif key in ('l', 'r', 'x'):
                scene.publish(String(data={'l': 'left', 'r': 'right', 'x': 'lost'}[key]))
            elif key == '3':
                hand.publish(Bool(data=True))
            elif key == '4':
                node.events.publish(DialogEvent(session_id=session.id, event=DialogEvent.ERROR,
                                                reason='Ошибка VoiceDialog'))
            elif key in ('6', '7'):
                talk.publish(Bool(data=key == '6'))
            elif key == '8':
                stop.call_async(Trigger.Request())
        node.close()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
