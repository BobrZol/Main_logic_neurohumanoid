#!/usr/bin/env python3
import rclpy
from geometry_msgs.msg import Point
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from std_msgs.msg import Bool, String


class MockCV(Node):
    """Преобразует события пульта в наблюдения виртуальной камеры."""

    def __init__(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Создаёт топики зрения. В начале собеседник слева от робота.
        """
        super().__init__('mock_cv')
        self.side = 'left'
        self.visible = self.create_publisher(Bool, 'cv/is_rector', 10)
        self.position = self.create_publisher(Point, 'cv/rector_pos', 10)
        self.hand = self.create_publisher(Point, 'cv/hand_pos', 10)
        self.error = self.create_publisher(String, 'cv/error', 10)
        self.create_subscription(String, 'mock/scene', self.on_scene, 10)
        self.create_subscription(Bool, 'mock/hand_extended', self.on_hand, 10)
        self.create_timer(0.2, self.observe)

    def on_scene(self, message: String) -> None:
        """
        Вход: message (String) — left, right или lost.
        Выход: None.
        Меняет положение собеседника или убирает его из кадра.
        """
        if message.data in ('left', 'right', 'lost'):
            self.side = message.data
            self.get_logger().info(f'Камера: {self.side}')
            self.observe()

    def observe(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Публикует координаты в метрах относительно начальной позы робота.
        """
        found = self.side != 'lost'
        self.visible.publish(Bool(data=found))
        if found:
            y = 1.0 if self.side == 'left' else -1.0
            self.position.publish(Point(x=1.0, y=y))

    def on_hand(self, message: Bool) -> None:
        """
        Вход: message (Bool) — человек протянул руку.
        Выход: None.
        Передаёт одно наблюдение руки, только если виден собеседник.
        """
        if not message.data:
            return
        if self.side == 'lost':
            self.error.publish(String(data='Камера не видит собеседника'))
            return
        self.hand.publish(Point(x=0.5, y=0.1, z=1.0))
        self.get_logger().info('Вижу протянутую руку')


def main() -> None:
    """
    Вход: нет.
    Выход: None.
    Запускает имитацию зрения.
    """
    rclpy.init()
    node = MockCV()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
