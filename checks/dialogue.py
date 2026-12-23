"""Проверка из demo.sh в изолированном домене с настоящим клиентом VoiceDialog."""
import os
from time import monotonic
from typing import Callable

import rclpy
from rclpy.action import ActionClient
from g1_interfaces.action import ExecuteMotion
from action_msgs.msg import GoalStatus, GoalStatusArray
from geometry_msgs.msg import PointStamped
from g1_voice_dialog.node import VoiceDialog
from g1_voice_dialog_interfaces.action import ExecuteRequest
from g1_voice_dialog_interfaces.msg import DialogEvent
from g1_interfaces.srv import ReserveArm
from loco_tracker_msgs.msg import LocoStatus
from std_msgs.msg import String
from std_srvs.srv import Trigger


def main() -> None:
    """
    Вход: нет.
    Выход: None.
    Проверяет запросы, отмену, защиту сеанса и освобождение трекера после диалога.
    """
    if not os.getenv('FAKE_SDK_DIR') or os.getenv('ROS_AUTOMATIC_DISCOVERY_RANGE') != 'LOCALHOST':
        raise RuntimeError('Только для локального demo.sh --test')
    rclpy.init()
    node = VoiceDialog()
    arm = ActionClient(node, ExecuteMotion, '/arm_control/execute_motion')
    statuses, refusals, targets = [], [], []
    node.create_subscription(LocoStatus, 'loco/status', statuses.append, 10)
    node.create_subscription(String, 'main/refusal', refusals.append, 10)
    node.create_subscription(PointStamped, 'cv/rector_pos', targets.append, 10)
    scene = node.create_publisher(String, 'mock/scene', 10)
    reserve = node.create_client(ReserveArm, 'loco/reserve_arm')
    stop = node.create_client(Trigger, 'main_logic/stop')

    def until(condition: Callable, limit: float = 10) -> None:
        """
        Вход: condition (Callable) — условие, limit (float) — секунды.
        Выход: None.
        Обрабатывает события до выполнения условия.
        """
        deadline = monotonic() + limit
        while not condition():
            assert monotonic() < deadline, (statuses[-1:], refusals[-3:])
            rclpy.spin_once(node, timeout_sec=0.1)

    def request(command: str, **args) -> dict:
        """
        Вход: command (str), args (dict) — аргументы VoiceDialog.
        Выход: dict — результат вызова клиента.
        Дожидается ответа от MainLogic.
        """
        call = session.request(command, args)
        until(call.done, 30)
        if command != 'tracking_status':
            print(command, call.result(), flush=True)
        return call.result()

    try:
        until(lambda: node.events.get_subscription_count() and node.logic.actions.server_is_ready()
              and node.logic.status.service_is_ready() and statuses and stop.service_is_ready()
              and reserve.service_is_ready() and scene.get_subscription_count()
              and arm.server_is_ready(), 30)
        session = node.open_dialog()
        until(lambda: node.current and session.rector_visible)
        bogus = node.logic.actions.send_goal_async(ExecuteRequest.Goal(
            session_id='not-our-session', command='handshake'))
        until(bogus.done)
        assert not bogus.result().accepted
        bad = reserve.call_async(ReserveArm.Request(acquire=True, reservation_id='invalid'))
        until(bad.done)
        assert not bad.result().success
        assert request('wave_hand', intent='requested')['status'] == 'rejected'
        assert request('wave_hand', intent='greeting')['status'] == 'rejected'
        assert request('start_tracking', target_name='Ливанов')['status'] == 'tracking'
        until(lambda: targets and statuses[-1].target_visible)
        assert targets[-1].header.frame_id == 'base_link' and targets[-1].point.y > 0
        assert request('tracking_status')['visible']
        assert request('stop_tracking')['status'] == 'stopped'
        assert request('start_tracking', target_name='Нет такого лица')['status'] == 'failed'
        # Ни одного сообщения с координатами ладони для рукопожатия не требуется.
        handshake = session.request('handshake', {})
        until(lambda: 'Протягиваю руку.' in session.notices.queue, 15)
        assert request('handshake')['status'] == 'rejected'
        until(handshake.done, 30)
        print('handshake', handshake.result(), flush=True)
        assert handshake.result()['status'] == 'simulated' and not handshake.result()['settled']
        assert request('start_tracking')['status'] == 'tracking'
        until(lambda: statuses[-1].enabled)
        session.finish('end_dialog')
        until(lambda: not statuses[-1].enabled)
        session = node.open_dialog()
        until(lambda: node.current is session and session.rector_visible)
        until(lambda: request('tracking_status')['status'] == 'idle')
        assert request('start_tracking')['status'] == 'tracking'
        node.events.publish(DialogEvent(session_id=session.id, event='dialog_error', reason='test_error'))
        until(lambda: any(x.data == 'test_error' for x in refusals) and not statuses[-1].enabled)
        until(lambda: 'test_error' in session.notices.queue)
        stop.call_async(Trigger.Request())
        until(lambda: any('остановки' in x.data for x in refusals))
        # Ожидаем завершения асинхронной остановки перед следующим жестом.
        until(lambda: request('tracking_status')['status'] == 'idle')
        motion_states = []
        node.create_subscription(GoalStatusArray, '/arm_control/execute_motion/_action/status',
                                 motion_states.append, 10)
        motion = node.logic.actions.send_goal_async(ExecuteRequest.Goal(
            session_id=session.id, command='handshake'))
        until(motion.done)
        handle = motion.result()
        assert handle.accepted
        result = handle.get_result_async()
        until(lambda: any(status.status == GoalStatus.STATUS_EXECUTING
                          for message in motion_states for status in message.status_list))
        handle.cancel_goal_async()
        until(result.done, 30)
        assert result.result().status == GoalStatus.STATUS_CANCELED
        print('Проверка завершена', flush=True)
    finally:
        node.close()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
