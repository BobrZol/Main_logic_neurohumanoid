#!/usr/bin/env python3
import rclpy
from std_msgs.msg import Bool, String


def main() -> None:
    """
    Вход: нет. Команды (str) вводятся с клавиатуры.
    Выход: None.
    Имитирует команды Duplex, ошибку и сигнал зрения о протянутой руке.
    """
    rclpy.init()
    node = rclpy.create_node('mock_duplex')
    command = node.create_publisher(String, 'duplex/command_received', 10)
    error = node.create_publisher(String, 'duplex/error', 10)
    hand = node.create_publisher(Bool, 'mock/hand_extended', 10)
    scene = node.create_publisher(String, 'mock/scene', 10)
    events = {
        '1': (command, String(data='wave')),
        '2': (command, String(data='handshake')),
        '3': (hand, Bool(data=True)),
        '4': (error, String(data='Тестовая ошибка Duplex')),
        '5': (command, String(data='turn')),
        '6': (command, String(data='talk')),
        '7': (command, String(data='end_talk')),
        '8': (command, String(data='stop')),
        'l': (scene, String(data='left')),
        'r': (scene, String(data='right')),
        'x': (scene, String(data='lost')),
    }
    print('1 — приветствие, 2 — предложить рукопожатие, 3 — протянуть руку')
    print('4 — ошибка Duplex, 5 — развернуться, 6 — говорить, 7 — закончить речь')
    print('8 — остановка с отказом, q — выход')
    print('Камера: l — слева, r — справа, x — вне кадра. После команды нажми Enter.')
    try:
        while rclpy.ok():
            key = input('> ').strip()
            if key == 'q':
                break
            if key not in events:
                print('Введи 1–8, l, r, x или q')
                continue
            publisher, message = events[key]
            if not publisher.get_subscription_count():
                print('Нет подписчика. Проверь запуск нод и повтори команду.')
                continue
            publisher.publish(message)
            print(f'{publisher.topic_name}: {message.data}')
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
