#!/usr/bin/env python3
from enum import Enum, auto

import rclpy
from action_msgs.msg import GoalStatus
from rclpy.action import ActionClient
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from std_msgs.msg import String
from std_srvs.srv import SetBool

from g1_interfaces.action import ExecuteMotion


class State(Enum):
    """Состояния робота во время диалога."""

    IDLE = auto()
    WAVING = auto()
    HANDSHAKING = auto()
    TURNING = auto()
    TALKING = auto()
    STOPPING = auto()


COMMANDS = {
    'wave': State.WAVING,
    'handshake': State.HANDSHAKING,
    'talk': State.TALKING,
    'turn': State.TURNING,
}


class MainLogic(Node):
    """Выполняет одну команду за раз и принимает остановку в любом состоянии."""

    def __init__(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Подключает Duplex, сервер жестов и сервис разворота.
        """
        super().__init__('main_logic')
        self.state = State.IDLE
        self.goal = None
        self.arm = ActionClient(self, ExecuteMotion, '/arm_control/execute_motion')
        self.loco = self.create_client(SetBool, 'loco/track')
        self.refusal = self.create_publisher(String, 'main/refusal', 10)
        self.create_subscription(
            String, 'duplex/command_received', self.on_command, 10,
            callback_group=ReentrantCallbackGroup(),
        )
        self.create_subscription(String, 'loco/status', self.on_status, 10)
        for topic in ('duplex/error', 'cv/error', 'arm/error', 'loco/error'):
            self.create_subscription(String, topic, self.on_error, 10)
        self.get_logger().info('IDLE')

        self.startup_timer = self.create_timer(0.2, self.check_servers)

    def check_servers(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Сообщает пульту через журнал, когда доступны оба исполнителя.
        """
        if self.arm.server_is_ready() and self.loco.service_is_ready():
            self.get_logger().info('ArmControl и LocoTracker готовы')
            self.startup_timer.cancel()

    def on_status(self, message: String) -> None:
        """
        Вход: message (String) — текущий шаг или итог поворота.
        Выход: None.
        Показывает ход разворота в журнале MainLogic.
        """
        self.get_logger().info(message.data)

    def refuse(self, reason: str) -> None:
        """
        Вход: reason (str) — причина отказа.
        Выход: None.
        Сообщает об отказе через журнал и отдельный топик без команд Duplex.
        """
        text = f'Не могу продолжить. Причина: {reason}'
        self.refusal.publish(String(data=text))
        self.get_logger().warning(text)

    def stop(self, reason: str = '') -> None:
        """
        Вход: reason (str) — причина отказа или пустая строка при конце речи.
        Выход: None.
        Прерывает текущую операцию и ждёт её завершения перед новым движением.
        """
        if self.state == State.STOPPING:
            return
        if reason:
            self.refuse(reason)
        if self.state == State.IDLE:
            return
        turning = self.state == State.TURNING
        self.state = State.STOPPING
        self.get_logger().info('STOPPING')
        if turning:
            self.loco.call_async(SetBool.Request(data=False))
        elif self.goal is not None:
            self.goal.cancel_goal_async()

    def on_error(self, message: String) -> None:
        """
        Вход: message (String) — описание ошибки модуля.
        Выход: None.
        Прерывает активную команду при ошибке.
        """
        self.get_logger().error(message.data)
        if self.state != State.IDLE:
            self.stop(message.data)

    async def on_command(self, message: String) -> None:
        """
        Вход: message (String) — распознанная команда.
        Выход: None.
        Выбирает действие, пропускает повторы и обрабатывает приоритетную остановку.
        """
        command = message.data.strip().lower()
        if command == 'stop':
            self.stop('получена команда остановки')
            return
        if command == 'end_talk':
            if self.state == State.TALKING:
                self.stop()
            return
        if command not in COMMANDS:
            self.get_logger().warning(f'Неизвестная команда: {command}')
            return
        if self.state != State.IDLE:
            self.get_logger().warning(f'Занят, пропускаю {command}')
            return

        self.state = COMMANDS[command]
        self.get_logger().info(self.state.name)
        try:
            if self.state == State.TURNING:
                await self.turn()
            else:
                await self.gesture(command)
        except Exception as error:
            self.refuse(f'Ошибка связи: {error}')
        finally:
            self.goal = None
            self.state = State.IDLE
            self.get_logger().info('IDLE')

    async def turn(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Запрашивает поворот и ждёт завершения шагов или отказа LocoTracker.
        """
        if not self.loco.service_is_ready():
            self.refuse('LocoTracker недоступен')
            return
        result = await self.loco.call_async(SetBool.Request(data=True))
        if not result.success and self.state != State.STOPPING:
            self.refuse(result.message)

    async def gesture(self, command: str) -> None:
        """
        Вход: command (str) — wave, handshake или talk.
        Выход: None.
        Отправляет цель ArmControl, обрабатывает отмену и результат.
        """
        if not self.arm.server_is_ready():
            self.refuse('ArmControl недоступен')
            return
        motion_name = 'wave_under_head' if command == 'wave' else command
        request = ExecuteMotion.Goal(motion_name=motion_name)
        self.goal = await self.arm.send_goal_async(request)
        if not self.goal.accepted:
            if self.state != State.STOPPING:
                self.refuse('ArmControl отклонил цель')
            return
        # Остановка могла прийти до подтверждения цели сервером.
        if self.state == State.STOPPING:
            self.goal.cancel_goal_async()
        response = await self.goal.get_result_async()
        result = response.result
        if response.status == GoalStatus.STATUS_CANCELED:
            self.get_logger().info('Жест отменён')
        elif response.status == GoalStatus.STATUS_SUCCEEDED and result.success:
            if result.status == 'accepted':
                self.get_logger().warning('Команда принята, завершение движения не подтверждено')
            else:
                self.get_logger().info(result.message or result.status)
        elif self.state != State.STOPPING:
            self.refuse(result.message or f'{result.status} (код {result.code})')


def main() -> None:
    """
    Вход: нет.
    Выход: None.
    Запускает обработку событий основной ноды.
    """
    rclpy.init()
    node = MainLogic()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
