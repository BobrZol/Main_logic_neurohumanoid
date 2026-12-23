#!/usr/bin/env python3
import rclpy
from geometry_msgs.msg import PointStamped
from g1_face_rec_interfaces.msg import Face, FaceArray
from tracking import RECTOR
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
        self.faces = self.create_publisher(FaceArray, 'cv/faces', 1)
        self.hand = self.create_publisher(PointStamped, 'cv/hand_pos', 10)
        self.error = self.create_publisher(String, 'cv/error', 10)
        self.create_subscription(String, 'mock/scene', self.on_scene, 10)
        self.create_subscription(Bool, 'mock/hand_extended', self.on_hand, 10)
        self.create_timer(0.1, self.observe)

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
        Имитирует кадр FaceRec с меткой ректора и углом относительно камеры.
        """
        found = self.side != 'lost'
        self.visible.publish(Bool(data=found))
        frame = FaceArray(width=640, height=480)
        frame.header.stamp = self.get_clock().now().to_msg()
        if found:
            angle = 0.35 if self.side == 'left' else -0.35
            frame.faces.append(Face(identity=RECTOR, is_known=True, azimuth_rad=angle))
        self.faces.publish(frame)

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
        point = PointStamped()
        point.header.frame_id = 'base_link'
        point.header.stamp = self.get_clock().now().to_msg()
        point.point.x = 0.5
        self.hand.publish(point)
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
