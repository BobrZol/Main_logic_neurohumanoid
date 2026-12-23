#!/usr/bin/env python3
"""Координатор диалога. Все переходы выполняет один поток ROS без блокирующих ожиданий."""
from functools import partial
from time import monotonic
from uuid import uuid4

import rclpy
from action_msgs.msg import GoalStatus
from geometry_msgs.msg import PointStamped
from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.action.server import ServerGoalHandle
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.task import Future
from std_msgs.msg import String
from std_srvs.srv import SetBool, Trigger

from g1_face_rec_interfaces.msg import FaceArray
from g1_interfaces.action import ExecuteMotion
from g1_interfaces.srv import ReserveArm
from g1_voice_dialog_interfaces.action import ExecuteRequest
from g1_voice_dialog_interfaces.msg import DialogEvent, DialogNotice
from g1_voice_dialog_interfaces.srv import TrackingStatus
from loco_tracker_msgs.msg import LocoStatus
from tracking import direction, select_face

PHASES = {'approach': 'Протягиваю руку.', 'hold': 'Удерживаю руку.', 'return': 'Возвращаю руку.'}


class MainLogic(Node):
    """Принимает запросы VoiceDialog и координирует трекер с сервером рукопожатия."""

    def __init__(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Подключает интерфейсы без запуска устройств или движения.
        """
        super().__init__('main_logic')
        self.session = ''
        self.busy = False
        self.interrupted = False
        self.closing = False
        self.child = None
        self.reservation = ''
        self.locked = False
        self.tracking = False
        self.target_name = ''
        self.frame = FaceArray()
        self.last_point = 0
        self.face_count = None
        self.status = LocoStatus()
        self.status_at = float('-inf')
        self.problem = ''
        self.offset = self.declare_parameter('camera_yaw_rad', 0.0).value
        self.motion = ActionClient(self, ExecuteMotion, '/arm_control/execute_motion')
        self.loco = self.create_client(SetBool, 'loco/enable')
        self.points = self.create_publisher(PointStamped, 'cv/rector_pos', 1)
        self.notices = self.create_publisher(DialogNotice, 'main_logic/dialog_notice', 10)
        self.refusal = self.create_publisher(String, 'main/refusal', 10)
        self.create_subscription(FaceArray, 'cv/faces', self.faces, 1)
        self.create_subscription(LocoStatus, 'loco/status', self.loco_status, 10)
        self.create_subscription(DialogEvent, 'voice_dialog/events', self.dialog, 10)
        for topic in ('cv/error', 'loco/error', 'arm/error', 'duplex/error'):
            self.create_subscription(String, topic, partial(self.error, source=topic), 10)
        self.create_service(TrackingStatus, 'main_logic/tracking_status', self.query)
        self.create_service(Trigger, 'main_logic/stop', self.stop)
        self.create_service(Trigger, 'main_logic/confirm_motion_finished', self.confirm_motion)
        self.create_service(ReserveArm, '/loco/reserve_arm', self.check_reservation)
        self.server = ActionServer(
            self, ExecuteRequest, 'main_logic/execute', self.execute,
            goal_callback=self.accept, cancel_callback=self.cancel,
            callback_group=ReentrantCallbackGroup())
        self.create_timer(0.2, self.watchdog)
        self.get_logger().info('IDLE')

    async def pause(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Уступает управление обработчикам ROS на 50 мс.
        """
        tick = Future(executor=self.executor)

        def wake() -> None:
            """
            Вход: нет.
            Выход: None.
            Возобновляет ожидающую корутину один раз.
            """
            timer.cancel()
            tick.set_result(None)

        timer = self.create_timer(0.05, wake)
        try:
            await tick
        finally:
            self.destroy_timer(timer)

    async def wait(self, future: Future, seconds: float) -> object:
        """
        Вход: future (Future) — запрос ROS, seconds (float) — предел ожидания.
        Выход: object — ответ исполнителя.
        При потере подтверждения блокирует новые движения.
        """
        deadline = monotonic() + seconds
        while not future.done():
            if monotonic() >= deadline:
                raise TimeoutError('Нет ответа исполнителя')
            await self.pause()
        return future.result()

    def notify(self, text: str) -> None:
        """
        Вход: text (str) — сообщение для разговора.
        Выход: None.
        Публикует разовое уведомление только в активный сеанс.
        """
        if self.session:
            self.notices.publish(DialogNotice(session_id=self.session, event_id=uuid4().hex, text=text))
            self.get_logger().info(f'MainLogic → VoiceDialog | dialog_notice {text}')

    def refuse(self, reason: str) -> None:
        """
        Вход: reason (str) — причина.
        Выход: None.
        Записывает отказ и публикует его для диагностики.
        """
        self.problem = reason
        self.get_logger().warning(f'MainLogic → main/refusal | {reason}')
        self.refusal.publish(String(data=reason))

    def dialog(self, event: DialogEvent) -> None:
        """
        Вход: event (DialogEvent) — событие VoiceDialog.
        Выход: None.
        Закрывает старые задачи при смене сеанса, игнорирует чужие ошибки.
        """
        self.get_logger().info(f'VoiceDialog → MainLogic | {event.event} {event.session_id[:8]} {event.reason}')
        if not event.session_id:
            return
        if event.event == DialogEvent.STARTED and event.session_id != self.session:
            if self.session:
                self.interrupt()
            self.session = event.session_id
            if not self.locked:
                self.problem = ''
        elif event.session_id == self.session:
            if event.event == DialogEvent.ENDED:
                self.session = ''
                self.interrupt()
            elif event.event == DialogEvent.ERROR:
                self.error(String(data=event.reason or 'Ошибка диалога'))

    def faces(self, frame: FaceArray) -> None:
        """
        Вход: frame (FaceArray) — наблюдения FaceRec.
        Выход: None.
        Передаёт трекеру только новые кадры выбранной цели.
        """
        stamp = frame.header.stamp
        timestamp = stamp.sec * 10**9 + stamp.nanosec
        if timestamp <= self.last_point or timestamp > self.get_clock().now().nanoseconds:
            return
        self.frame = frame
        self.last_point = timestamp
        if len(frame.faces) != self.face_count:
            self.face_count = len(frame.faces)
            self.get_logger().info(f'FaceRec → MainLogic | лиц в кадре {self.face_count}')
        if self.tracking and not self.interrupted and not self.status.use_waist:
            target = direction(frame, self.target_name, self.get_clock().now().nanoseconds, self.offset)
            if target:
                self.points.publish(target)

    def loco_status(self, status: LocoStatus) -> None:
        """
        Вход: status (LocoStatus) — состояние трекера.
        Выход: None.
        Сообщает о потере цели и следит за режимом управления.
        """
        old = self.status.state
        if (self.status_at == float('-inf') or old != status.state
                or self.status.target_visible != status.target_visible or self.status.facing != status.facing):
            self.get_logger().info(f'LocoTracker → MainLogic | {status.state_name} '
                                   f'visible={status.target_visible} facing={status.facing}')
        self.status = status
        self.status_at = monotonic()
        if self.tracking and old != status.state and status.state == LocoStatus.LOST:
            self.notify('Потерял собеседника из виду.')
        if self.tracking and not self.interrupted and (status.use_waist or status.state == LocoStatus.FAULT):
            self.error(String(data='Сопровождение недоступно'))

    def watchdog(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Прерывает сопровождение при исчезновении статуса трекера.
        """
        if self.reservation and not self.locked and not self.interrupted and not self.stationary():
            self.error(String(data='Не подтверждена остановка трекера во время жеста'))
        if self.tracking and not self.interrupted and monotonic() - self.status_at > 1.0:
            self.error(String(data='Пропала связь с LocoTracker'))

    def query(self, request: TrackingStatus.Request, reply: TrackingStatus.Response) -> TrackingStatus.Response:
        """
        Вход: request (TrackingStatus.Request), reply (TrackingStatus.Response).
        Выход: TrackingStatus.Response — состояние без смены цели.
        Проверяет принадлежность запроса текущему разговору.
        """
        if not self.session or request.session_id != self.session:
            return TrackingStatus.Response(status='invalid_session')
        fresh = monotonic() - self.status_at < 1.0
        reply.status = 'blocked' if self.locked else 'idle'
        if self.closing:
            reply.status = 'stopping'
        if self.tracking:
            reply.status = self.status.state_name.lower() if fresh else 'unavailable'
            reply.turn_ready = fresh and self.status.turn_ready
            reply.visible = fresh and self.status.target_visible
        else:
            reply.visible = direction(self.frame, '', self.get_clock().now().nanoseconds, self.offset) is not None
        reply.reason = self.problem
        self.get_logger().info(f'VoiceDialog ↔ MainLogic | tracking_status {reply.status} visible={reply.visible}')
        return reply

    def stationary(self) -> bool:
        """
        Вход: нет.
        Выход: bool — есть свежее подтверждение освобождения трекера.
        Проверяет состояние ног и владение arm_sdk.
        """
        return (monotonic() - self.status_at < 0.6 and self.status.state == LocoStatus.IDLE
                and not self.status.enabled and not self.status.arm_sdk_owned and not self.status.use_waist)

    def check_reservation(self, req: ReserveArm.Request, res: ReserveArm.Response) -> ReserveArm.Response:
        """
        Вход: req (ReserveArm.Request), res (ReserveArm.Response).
        Выход: ReserveArm.Response — подтверждение только текущего ID.
        Исполнители могут перепроверить уже выданный MainLogic резерв.
        """
        res.success = bool(req.acquire and self.reservation and req.reservation_id == self.reservation
                           and self.stationary() and not self.interrupted and not self.locked)
        res.message = 'reserved' if res.success else 'Нет активного разрешения MainLogic'
        self.get_logger().info(f'ArmControl ↔ MainLogic | reserve_arm {req.reservation_id[:8]} ok={res.success}')
        return res

    async def enable(self, value: bool) -> None:
        """
        Вход: value (bool) — включить или остановить слежение.
        Выход: None.
        Ждёт подтверждения сервиса, при остановке также ждёт новый статус IDLE.
        """
        if not self.loco.service_is_ready():
            raise RuntimeError('Нет сервиса loco/enable')
        self.get_logger().info(f'MainLogic → LocoTracker | loco/enable={value}')
        reply = await self.wait(self.loco.call_async(SetBool.Request(data=value)), 8.0)
        self.get_logger().info(f'LocoTracker → MainLogic | ok={reply.success} {reply.message}')
        if not reply.success:
            raise RuntimeError(reply.message or 'Трекер отклонил запрос')
        if not value:
            after = self.status_at
            deadline = monotonic() + 1.5
            while self.status_at <= after or not self.stationary():
                if monotonic() >= deadline:
                    raise TimeoutError('Трекер не подтвердил остановку')
                await self.pause()
            self.get_logger().info('MainLogic | подтверждён IDLE трекера')

    async def disable(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Прекращает отправку целей и выключает трекер.
        """
        self.tracking = False
        self.target_name = ''
        try:
            await self.enable(False)
        except Exception as exc:
            self.locked = True
            self.refuse(f'Остановка не подтверждена: {exc}')
            self.notify(self.problem)

    def interrupt(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Запрашивает отмену жеста или остановку длительного сопровождения.
        """
        self.interrupted = True
        if self.child is not None and self.child.accepted:
            self.get_logger().info('MainLogic → ArmControl | запрос отмены')
            self.child.cancel_goal_async()
        if self.tracking and not self.busy and not self.closing:
            self.closing = True
            self.executor.create_task(self.stop_background())

    async def stop_background(self) -> None:
        """
        Вход: нет.
        Выход: None.
        Блокирует новые цели, пока останавливается фоновое сопровождение.
        """
        try:
            await self.disable()
        finally:
            self.closing = False

    def error(self, message: String, *, source: str = 'MainLogic') -> None:
        """
        Вход: message (String) — ошибка, source (str) — источник.
        Выход: None.
        Прерывает активную работу и сообщает об отказе.
        """
        self.get_logger().info(f'{source} | ошибка {message.data}')
        if (self.busy or self.tracking) and not self.interrupted:
            self.refuse(message.data)
            self.notify(message.data)
            self.interrupt()

    def stop(self, request: Trigger.Request, reply: Trigger.Response) -> Trigger.Response:
        """
        Вход: request (Trigger.Request), reply (Trigger.Response).
        Выход: Trigger.Response — подтверждение запроса остановки.
        Прерывает действие и публикует причину отказа.
        """
        reason = 'Получена команда остановки'
        self.refuse(reason)
        self.notify(reason)
        self.interrupt()
        reply.success = True
        reply.message = 'Остановка запрошена'
        return reply

    def confirm_motion(self, request: Trigger.Request, reply: Trigger.Response) -> Trigger.Response:
        """
        Вход: request (Trigger.Request), reply (Trigger.Response).
        Выход: Trigger.Response — снята ли блокировка руки.
        Только для оператора после ручной проверки возврата руки. Движение не запускает.
        """
        if self.busy or self.closing or self.tracking or not self.stationary():
            reply.message = 'Сначала дождитесь остановки и актуального статуса трекера'
        elif not self.locked or not self.reservation:
            reply.message = 'Нет ожидающего подтверждения жеста'
        else:
            self.reservation = ''
            self.locked = False
            self.problem = ''
            reply.success = True
            reply.message = 'Оператор подтвердил окончание движения'
            self.get_logger().info(reply.message)
        return reply

    def accept(self, request: ExecuteRequest.Goal) -> GoalResponse:
        """
        Вход: request (ExecuteRequest.Goal) — команда VoiceDialog.
        Выход: GoalResponse — принять или отклонить.
        Проверяет сеанс, аргументы и взаимоисключение действий.
        """
        self.get_logger().info(f'VoiceDialog → MainLogic | {request.command} {request.session_id[:8]}')
        if self.busy or self.closing or self.locked or not self.session or self.session != request.session_id:
            self.get_logger().info('MainLogic → VoiceDialog | REJECT — занят, заблокирован или другой сеанс')
            return GoalResponse.REJECT
        if request.command not in ('handshake', 'start_tracking', 'stop_tracking'):
            self.get_logger().info('MainLogic → VoiceDialog | REJECT — неизвестная команда')
            return GoalResponse.REJECT
        if request.intent:
            self.get_logger().info('MainLogic → VoiceDialog | REJECT — лишний intent')
            return GoalResponse.REJECT
        if request.target_name and request.command != 'start_tracking':
            self.get_logger().info('MainLogic → VoiceDialog | REJECT — лишняя цель')
            return GoalResponse.REJECT
        self.busy = True
        self.interrupted = False
        self.problem = ''
        return GoalResponse.ACCEPT

    def cancel(self, goal: ServerGoalHandle) -> CancelResponse:
        """
        Вход: goal (ServerGoalHandle) — запрос отмены.
        Выход: CancelResponse — согласие на отмену.
        Передаёт прерывание дочерней цели.
        """
        self.interrupt()
        self.get_logger().info('VoiceDialog → MainLogic | отмена принята')
        return CancelResponse.ACCEPT

    async def start(self, name: str) -> ExecuteRequest.Result:
        """
        Вход: name (str) — запрошенная метка лица.
        Выход: ExecuteRequest.Result — статус сопровождения.
        Выбирает цель по свежему кадру и включает поворот ногами.
        """
        if self.status.use_waist or self.status.arm_sdk_owned or monotonic() - self.status_at > 1:
            raise ValueError('Нет свежего статуса трекера в режиме только ног')
        point = direction(self.frame, name, self.get_clock().now().nanoseconds, self.offset)
        if point is None:
            raise ValueError('Нет однозначной видимой цели. Уточните имя.')
        if self.tracking:
            await self.disable()
            point = direction(self.frame, name, self.get_clock().now().nanoseconds, self.offset)
            if point is None:
                raise ValueError('Цель потеряна во время смены сопровождения')
        if self.locked or self.interrupted:
            raise ValueError('Сопровождение прервано')
        # После выбора известного лица не переключаемся на другого человека при потере.
        selected = select_face(self.frame, name)
        self.target_name = selected.identity if selected and selected.is_known else name
        self.tracking = True
        self.points.publish(point)
        self.get_logger().info(f'MainLogic → LocoTracker | первая цель x={point.point.x:.2f} y={point.point.y:.2f}')
        await self.enable(True)
        return ExecuteRequest.Result(status='tracking', turn_ready=True)

    def cancel_late_goal(self, future: Future) -> None:
        """
        Вход: future (Future) — запоздавший ответ на запрос движения.
        Выход: None.
        Отменяет поздно принятую цель после истечения таймаута клиента.
        """
        if not future.cancelled() and future.exception() is None:
            handle = future.result()
            if handle.accepted:
                handle.cancel_goal_async()

    async def gesture(self, parent: ServerGoalHandle) -> ExecuteRequest.Result:
        """
        Вход: parent (ServerGoalHandle) — запрос VoiceDialog.
        Выход: ExecuteRequest.Result — результат исполнителя.
        Останавливает трекер, присваивает ID и ждёт возврата руки.
        """
        if not self.motion.server_is_ready():
            raise ValueError('Исполнитель жеста недоступен')
        if not self.loco.service_is_ready():
            raise ValueError('Трекер недоступен, движение руки запрещено')
        await self.disable()
        if self.locked or self.interrupted:
            raise ValueError('Нет разрешения на жест')
        self.reservation = uuid4().hex
        returned = False
        goal = ExecuteMotion.Goal(motion_name='handshake', reservation_id=self.reservation)

        def feedback(event) -> None:
            """
            Вход: event (ExecuteMotion.FeedbackMessage) — фаза движения.
            Выход: None.
            Переводит фазы рукопожатия в короткие реплики.
            """
            nonlocal returned
            self.get_logger().info(f'ArmControl → MainLogic | {event.feedback.status}')
            if event.feedback.status == 'done':
                returned = True
            text = PHASES.get(event.feedback.status)
            if text and parent.is_active and not self.interrupted:
                self.get_logger().info(f'MainLogic → VoiceDialog | feedback {text}')
                parent.publish_feedback(ExecuteRequest.Feedback(text=text))

        self.get_logger().info(f'MainLogic → ArmControl | handshake {self.reservation[:8]}')
        sent = self.motion.send_goal_async(goal, feedback_callback=feedback)
        try:
            self.child = await self.wait(sent, 4)
        except TimeoutError:
            sent.add_done_callback(self.cancel_late_goal)
            raise
        self.get_logger().info(f'ArmControl → MainLogic | accepted={self.child.accepted}')
        if not self.child.accepted:
            self.reservation = ''
            raise ValueError('Исполнитель отклонил цель')
        if self.interrupted:
            self.get_logger().info('MainLogic → ArmControl | запрос отмены')
            self.child.cancel_goal_async()
        outcome = await self.wait(self.child.get_result_async(), 35)
        result = outcome.result
        self.get_logger().info(f'ArmControl → MainLogic | {result.status} {result.message}')
        canceled_safely = (outcome.status == GoalStatus.STATUS_CANCELED
                           and result.status == 'canceled' and returned)
        if canceled_safely or result.status in (
            'completed', 'simulated', 'rejected', 'controller_unavailable', 'tracking_priority'
        ):
            self.reservation = ''
        else:
            self.locked = True
        if outcome.status != GoalStatus.STATUS_SUCCEEDED or not result.success:
            raise ValueError(result.message or result.status)
        if result.status == 'accepted':
            self.problem = 'Команда принята. Возврат руки не подтверждён.'
            self.notify(self.problem)
        return ExecuteRequest.Result(status=result.status, reason=result.message,
                                     settled=result.status == 'completed')

    async def execute(self, goal: ServerGoalHandle) -> ExecuteRequest.Result:
        """
        Вход: goal (ServerGoalHandle) — принятая цель VoiceDialog.
        Выход: ExecuteRequest.Result — итог для голосовой ноды.
        Обрабатывает команду, отмену и завершение диалога.
        """
        result = ExecuteRequest.Result(status='failed')
        command = goal.request.command
        try:
            if self.interrupted or self.session != goal.request.session_id:
                raise ValueError('Сеанс закрыт')
            if command == 'start_tracking':
                result = await self.start(goal.request.target_name)
            elif command == 'stop_tracking':
                await self.disable()
                if self.locked:
                    raise ValueError(self.problem)
                result = ExecuteRequest.Result(status='stopped')
            else:
                result = await self.gesture(goal)
        except Exception as exc:
            if self.reservation:
                self.locked = True
                if self.child is not None and self.child.accepted:
                    self.get_logger().info('MainLogic → ArmControl | запрос отмены')
                    self.child.cancel_goal_async()
            result.reason = str(exc)
            if not self.interrupted:
                self.refuse(result.reason)
        finally:
            if (self.interrupted or result.status == 'failed') and self.tracking:
                await self.disable()
            self.child = None
            self.busy = False
        if goal.is_cancel_requested:
            goal.canceled()
            result.status = 'canceled'
        elif result.status == 'failed' or self.interrupted:
            goal.abort()
            result.status = 'failed'
            result.reason = self.problem or result.reason or 'Действие прервано'
        else:
            goal.succeed()
        state = 'BLOCKED' if self.locked else ('TRACKING' if self.tracking else 'IDLE')
        self.get_logger().info(f'MainLogic → VoiceDialog | {command} {result.status} '
                               f'{result.reason} | MainLogic={state}')
        return result


def main() -> None:
    """
    Вход: нет.
    Выход: None.
    Запускает однопоточный диспетчер ROS 2.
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
