#!/usr/bin/env python3
import time

import rclpy
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.action.server import ServerGoalHandle
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from geometry_msgs.msg import Point

from g1_interfaces.action import ExecuteMotion


class MockArm(Node):
    """Имитирует ArmControl без подключения к оборудованию."""

    def __init__(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Создаёт сервер жестов и подписку на имитацию сигнала зрения.
        """
        super().__init__('mock_arm')
        self.hand_visible = False
        self.create_subscription(Point, 'cv/hand_pos', self.on_hand, 10)
        self.server = ActionServer(
            self, ExecuteMotion, '/arm_control/execute_motion', self.execute,
            goal_callback=self.accept_goal,
            cancel_callback=self.cancel,
            callback_group=ReentrantCallbackGroup(),
        )
        self.get_logger().info('Mock ArmControl готов')

    def on_hand(self, message: Point) -> None:
        """
        Вход: message (Point) — координаты протянутой руки.
        Выход: None.
        Сохраняет сигнал для текущего рукопожатия.
        """
        self.hand_visible = message.x > 0.0

    def accept_goal(self, request: ExecuteMotion.Goal) -> GoalResponse:
        """
        Вход: request (ExecuteMotion.Goal) — запрошенный жест.
        Выход: GoalResponse — решение сервера.
        Принимает только известные жесты.
        """
        if request.motion_name in ('wave_under_head', 'handshake', 'talk'):
            return GoalResponse.ACCEPT
        return GoalResponse.REJECT

    def cancel(self, goal: ServerGoalHandle) -> CancelResponse:
        """
        Вход: goal (ServerGoalHandle) — отменяемая цель.
        Выход: CancelResponse — согласие на отмену.
        Разрешает прервать имитацию жеста.
        """
        return CancelResponse.ACCEPT

    def execute(self, goal: ServerGoalHandle) -> ExecuteMotion.Result:
        """
        Вход: goal (ServerGoalHandle) — принятая цель.
        Выход: ExecuteMotion.Result — описание результата.
        Имитирует жест, во время разговора чередует движения до отмены.
        """
        gesture = goal.request.motion_name
        waiting = gesture == 'handshake'
        self.hand_visible = False
        deadline = time.monotonic() + (5 if waiting else 2)
        if gesture == 'talk':
            deadline = time.monotonic()
            palm_open = False
        else:
            self.get_logger().info('Жду руку' if waiting else 'Машу рукой')

        while rclpy.ok():
            if goal.is_cancel_requested:
                goal.canceled()
                return ExecuteMotion.Result(status='canceled', code=-1, message='Отмена')
            if waiting and self.hand_visible:
                waiting = False
                self.get_logger().info('Пожимаю руку')
                deadline = time.monotonic() + 2
            if time.monotonic() >= deadline:
                if gesture == 'talk':
                    palm_open = not palm_open
                    stage = 'Раскрываю ладонь' if palm_open else 'Опускаю кисть'
                    self.get_logger().info(stage)
                    goal.publish_feedback(ExecuteMotion.Feedback(status=stage))
                    deadline = time.monotonic() + 1.5
                    continue
                if waiting:
                    goal.abort()
                    return ExecuteMotion.Result(
                        status='hand_timeout', code=-1, message='Рука не обнаружена'
                    )
                goal.succeed()
                return ExecuteMotion.Result(
                    success=True, status='simulated', code=0, message=f'Выполнено: {gesture}'
                )
            time.sleep(0.05)
        return ExecuteMotion.Result(status='shutdown', code=-1, message='Остановка сервера')


def main() -> None:
    """
    Вход: нет.
    Выход: None.
    Запускает сервер с отдельным потоком для обработки сигналов и отмены.
    """
    rclpy.init()
    node = MockArm()
    executor = MultiThreadedExecutor(num_threads=2)
    executor.add_node(node)
    try:
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        executor.shutdown()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
