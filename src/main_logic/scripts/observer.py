#!/usr/bin/env python3
"""Пассивная запись событий MainLogic и VoiceDialog из /rosout для сверки с видео."""
from datetime import datetime
from pathlib import Path
from time import time_ns

import rclpy
from rcl_interfaces.msg import Log
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node


def main() -> None:
    """
    Вход: нет.
    Выход: None.
    Создаёт отдельный журнал прогона и пишет только новые события MainLogic.
    """
    directory = Path.cwd() / 'runs'
    directory.mkdir(exist_ok=True)
    path = directory / f'{datetime.now():%Y-%m-%d_%H-%M-%S-%f}.log'
    rclpy.init()
    node = Node('interaction_observer', enable_rosout=False, start_parameter_services=False)
    try:
        with path.open('x', encoding='utf-8', buffering=1) as stream:
            def write(stamp: int, text: str) -> None:
                """
                Вход: stamp (int) — время Unix в нс, text (str) — событие.
                Выход: None.
                Пишет строку с локальным временем и миллисекундами в терминал и файл.
                """
                seconds, ns = divmod(stamp, 10**9)
                clock = datetime.fromtimestamp(seconds).astimezone()
                line = f'{clock:%Y-%m-%d %H:%M:%S}.{ns // 10**6:03d} {clock:%z}  {" ".join(text.splitlines())}'
                print(line, file=stream)
                print(line, flush=True)

            def receive(event: Log) -> None:
                """
                Вход: event (Log) — запись ROS.
                Выход: None.
                Сохраняет исходное время события, без задержки доставки.
                """
                if event.name == 'main_logic' or (event.name == 'voice_dialog' and event.msg.startswith('[VOICE ')):
                    write(event.stamp.sec * 10**9 + event.stamp.nanosec, event.msg)

            node.create_subscription(Log, '/rosout', receive, 200)
            path.chmod(0o600)
            write(time_ns(), f'Начало записи — {path}')
            try:
                rclpy.spin(node)
            except (KeyboardInterrupt, ExternalShutdownException):
                pass
            write(time_ns(), 'Конец записи')
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
