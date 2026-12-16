#!/usr/bin/env python3
from math import atan2, degrees
from time import monotonic

import rclpy
from geometry_msgs.msg import Point
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.task import Future
from std_msgs.msg import Bool, String
from std_srvs.srv import SetBool


class MockLoco(Node):
    """Имитирует разворот на месте шагами до 15 градусов."""

    def __init__(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Подключает зрение, сервис поворота и сообщения о ходе разворота.
        """
        super().__init__('mock_loco')
        self.heading = 0.0
        self.target = 0.0
        self.last_seen = float('-inf')
        self.turn = None
        self.status = self.create_publisher(String, 'loco/status', 10)
        self.error = self.create_publisher(String, 'loco/error', 10)
        self.create_subscription(Point, 'cv/rector_pos', self.on_position, 10)
        self.create_subscription(Bool, 'cv/is_rector', self.on_visibility, 10)
        # Второй запрос (остановка) должен проходить во время первого.
        self.create_service(SetBool, 'loco/track', self.track,
                            callback_group=ReentrantCallbackGroup())
        self.create_timer(0.6, self.step)

    def on_position(self, point: Point) -> None:
        """
        Вход: point (Point) — координаты человека в начальной системе отсчёта.
        Выход: None.
        Определяет требуемый курс в градусах.
        """
        angle = degrees(atan2(point.y, point.x))
        if angle != self.target or self.last_seen == float('-inf'):
            self.get_logger().info(f'Цель {angle:.0f}°')
        self.target = angle
        self.last_seen = monotonic()

    def on_visibility(self, message: Bool) -> None:
        """
        Вход: message (Bool) — видит ли камера собеседника.
        Выход: None.
        Сбрасывает устаревшее наблюдение при потере человека.
        """
        if not message.data:
            self.last_seen = float('-inf')

    async def track(self, request: SetBool.Request, response: SetBool.Response) -> SetBool.Response:
        """
        Вход: request (SetBool.Request) — начать или остановить, response (SetBool.Response).
        Выход: SetBool.Response — итог поворота или подтверждение остановки.
        Ожидает шаги, оставляя обработку камеры и остановки доступной.
        """
        if not request.data:
            if self.turn is not None:
                self.finish(False, 'Разворот остановлен')
            return SetBool.Response(success=True, message='Остановлено')
        if self.turn is not None:
            return SetBool.Response(success=False, message='Поворот уже выполняется')
        self.turn = Future(executor=self.executor)
        return await self.turn

    def finish(self, success: bool, detail: str) -> None:
        """
        Вход: success (bool) — успех, detail (str) — причина завершения.
        Выход: None.
        Останавливает шаги и возвращает результат ожидающему клиенту.
        """
        self.get_logger().info(detail)
        self.status.publish(String(data=detail))
        self.turn.set_result(SetBool.Response(success=success, message=detail))
        self.turn = None

    def step(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Имитирует шаг в сторону кратчайшего поворота и проверяет свежесть цели.
        """
        if self.turn is None:
            return
        if monotonic() - self.last_seen > 1.0:
            reason = 'Нет координат собеседника'
            self.error.publish(String(data=reason))
            self.finish(False, reason)
            return
        delta = (self.target - self.heading + 180) % 360 - 180
        if abs(delta) > 1:
            self.heading += max(-15.0, min(15.0, delta))
            side = 'влево' if delta > 0 else 'вправо'
            text = f'Шаг {side}, курс {self.heading:.0f}°'
            self.get_logger().info(text)
            self.status.publish(String(data=text))
        if abs(delta) <= 15:
            self.finish(True, 'Повернулся к собеседнику')


def main() -> None:
    """
    Вход: нет.
    Выход: None.
    Запускает имитацию разворота.
    """
    rclpy.init()
    node = MockLoco()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
