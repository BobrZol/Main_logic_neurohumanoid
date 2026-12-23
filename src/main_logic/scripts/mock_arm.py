#!/usr/bin/env python3
"""Только симуляция. Нода не импортирует библиотеки робота."""
from time import monotonic, sleep

import rclpy
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.action.server import ServerGoalHandle
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from std_msgs.msg import Bool, String
from g1_interfaces.action import ExecuteMotion
from g1_voice_dialog_interfaces.msg import DialogEvent


class MockArm(Node):
    """Показывает разговорные жесты и при отсутствии MuJoCo заменяет рукопожатие."""

    def __init__(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Создаёт запасной сервер только по явному параметру демо.
        """
        super().__init__('mock_arm')
        self.talking = False
        self.opened = False
        self.create_timer(1.5, self.animate)
        self.create_subscription(Bool, 'mock/talk', self.talk, 10)
        self.create_subscription(String, 'main/refusal', self.stop, 10)
        self.create_subscription(DialogEvent, 'voice_dialog/events', self.stop, 10)
        if self.declare_parameter('simulate_handshake', False).value:
            self.server = ActionServer(
                self, ExecuteMotion, '/arm_control/execute_motion', self.execute,
                goal_callback=self.accept, cancel_callback=self.cancel,
                callback_group=ReentrantCallbackGroup())
            self.get_logger().warning('Рукопожатие имитируется таймером без MuJoCo')

    def talk(self, message: Bool) -> None:
        """
        Вход: message (Bool) — идёт ли реплика.
        Выход: None.
        Включает или выключает имитацию лёгких движений.
        """
        if self.talking == message.data:
            return
        self.talking = message.data
        self.opened = False
        self.get_logger().info('TALKING' if self.talking else 'Жесты завершены')

    def stop(self, event: String | DialogEvent) -> None:
        """
        Вход: event (String | DialogEvent) — завершение разговора или отказ.
        Выход: None.
        Останавливает имитацию.
        """
        if self.talking:
            self.talk(Bool(data=False))

    def animate(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Чередует две фазы жеста в журнале.
        """
        if self.talking:
            self.opened = not self.opened
            self.get_logger().info('Раскрываю ладонь' if self.opened else 'Опускаю кисть')

    def accept(self, request: ExecuteMotion.Goal) -> GoalResponse:
        """
        Вход: request (ExecuteMotion.Goal) — цель MainLogic.
        Выход: GoalResponse — решение о приёме.
        Проверяет имя и наличие ID.
        """
        if request.motion_name == 'handshake' and request.reservation_id:
            return GoalResponse.ACCEPT
        return GoalResponse.REJECT

    def cancel(self, goal: ServerGoalHandle) -> CancelResponse:
        """
        Вход: goal (ServerGoalHandle) — текущий жест.
        Выход: CancelResponse — подтверждение отмены.
        Разрешает прерывание.
        """
        return CancelResponse.ACCEPT

    def execute(self, goal: ServerGoalHandle) -> ExecuteMotion.Result:
        """
        Вход: goal (ServerGoalHandle) — рукопожатие.
        Выход: ExecuteMotion.Result — имитация или отмена.
        Имитирует фиксированное движение без ожидания ладони.
        """
        for phase in ('approach', 'hold', 'return'):
            goal.publish_feedback(ExecuteMotion.Feedback(status=phase))
            deadline = monotonic() + 1
            while monotonic() < deadline:
                if goal.is_cancel_requested:
                    goal.publish_feedback(ExecuteMotion.Feedback(status='done'))
                    goal.canceled()
                    return ExecuteMotion.Result(status='canceled')
                sleep(0.05)
        goal.succeed()
        return ExecuteMotion.Result(success=True, status='simulated', message='Имитация рукопожатия')


def main() -> None:
    """
    Вход: нет.
    Выход: None.
    Запускает обработку событий заглушки.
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
