"""Exercise DDS and the actual voice loop locally. No remote API, SDK or real devices."""
import base64
import json
import queue
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import rclpy
from PIL import Image
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CompressedImage
from std_msgs.msg import Bool

from g1_voice_dialog import audio, voice, wake
from g1_voice_dialog.node import VoiceDialog, spin
from g1_voice_dialog_interfaces.action import ExecuteRequest
from g1_voice_dialog_interfaces.msg import DialogEvent, DialogNotice
from g1_voice_dialog_interfaces.srv import TrackingStatus

PCM = b"\xe8\x03" * 320


def until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError(f"Timed out waiting for {predicate}")


class LocalLive:
    """A pollable test socket that speaks the existing session and delegation protocol."""

    def __init__(self):
        self.reader, self.writer = socket.socketpair()
        self.sock = self
        self.connected = True
        self.input = queue.Queue()
        self.sent = []
        self.closed = threading.Event()

    def fileno(self):
        return self.reader.fileno()

    def pending(self):
        return 0

    def settimeout(self, value):
        self.reader.settimeout(value)

    def recv(self):
        self.reader.recv(1)
        return json.dumps(self.input.get_nowait())

    def inject(self, kind, **fields):
        self.input.put(dict(type=kind, **fields))
        self.writer.sendall(b"x")

    def send(self, message):
        event = json.loads(message)
        self.sent.append(event)
        if event["type"] == "session.start":
            self.inject("session.started", session={"model": "gpt-live-1.1"})
        if event["type"] == "session.close":
            self.inject("session.closed")

    def events(self, kind):
        return [event for event in self.sent if event["type"] == kind]

    def close(self, timeout=None):
        self.shutdown()

    def shutdown(self):
        self.connected = False
        self.reader.close()
        self.writer.close()
        self.closed.set()

    def delegate(self, name, **args):
        uid = uuid4().hex
        self.inject("session.delegation.created", delegation={"target": "responses", "id": uid})
        call = {"type": "function_call", "status": "completed", "call_id": uid,
                "name": name, "arguments": json.dumps(args)}
        self.inject("response.event", delegation_id=uid, event={
            "type": "response.completed", "response": {"id": uid, "output": [call]}})
        return uid

    def result(self, uid):
        def match():
            for event in self.events("response.item.create"):
                if event["item"]["call_id"] == uid:
                    output = event["item"]["output"]
                    return json.loads(output) if isinstance(output, str) else output
        return until(match)


class FakeMic:
    device = "Jieli"

    def __init__(self):
        self.voiced = threading.Event()

    def read(self):
        time.sleep(0.004)
        return PCM if self.voiced.is_set() else bytes(640)

    def clear(self):
        pass


class Bench:
    def __init__(self, monkeypatch):
        self.stop = threading.Event()
        self.mic = FakeMic()
        self.sockets = []
        self.played = []
        self.standby = 0
        self.now = 100.0

        def connect(*args, **kwargs):
            ws = LocalLive()
            self.sockets.append(ws)
            return ws

        def recognizer(*args):
            self.standby += 1
            fake = Mock()
            fake.AcceptWaveform.return_value = True
            fake.Result.return_value = '{"text":"кекс","result":[{"conf":1.0}]}'
            return fake

        self.speaker = Mock()
        self.speaker.PlayStream.side_effect = self._play
        monkeypatch.setattr(voice, "EchoCanceller", lambda: Mock(clean=lambda block: block))
        monkeypatch.setattr(wake, "phrase_recognizer", recognizer)
        monkeypatch.setattr("g1_voice_dialog.transport.websocket.create_connection", connect)
        monkeypatch.setattr(voice, "time", SimpleNamespace(monotonic=lambda: self.now))
        monkeypatch.setattr(audio, "time", SimpleNamespace(sleep=lambda _: None, monotonic=time.monotonic))

    def _play(self, app, stream, pcm):
        self.played.append(pcm)
        return 0, None

    def worker(self, open_dialog, stop):
        settings = {"G1_PROXY_ADDR": "localhost:1", "G1_PROXY_USER": "test",
                    "G1_PROXY_PASSWORD": "test", "OPENAI_API_KEY": "test"}
        voice.serve(open_dialog, stop, settings, object(), self.speaker, self.mic)

    def activate(self):
        count = len(self.sockets)
        until(lambda: self.standby == count + 1)
        self.mic.voiced.set()
        time.sleep(0.06)
        self.mic.voiced.clear()
        until(lambda: len(self.sockets) > count)
        ws = self.sockets[-1]
        until(lambda: ws.events("session.input_audio.append"))
        return ws


class Peers(Node):
    """Test doubles only. MainLogic is not shipped with the node."""

    def __init__(self, namespace, with_logic, *, cli_args=None):
        super().__init__("peers", namespace=namespace, cli_args=cli_args)
        self.events = []
        self.goals = []
        self.queries = []
        self.cancelled = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.create_subscription(DialogEvent, "voice_dialog/events", self.events.append, 10)
        self.notices = self.create_publisher(DialogNotice, "main_logic/dialog_notice", 10)
        self.rector = self.create_publisher(Bool, "cv/is_rector", 1)
        self.cameras = {
            view: self.create_publisher(CompressedImage, f"cv/{view}/image_raw/compressed",
                                        qos_profile_sensor_data) for view in ("front", "down")
        }
        self.server = None
        self.allow_handshake = True
        if with_logic:
            self.server = ActionServer(
                self, ExecuteRequest, "main_logic/execute", self.execute,
                callback_group=ReentrantCallbackGroup(),
                goal_callback=self.accept,
                cancel_callback=lambda _: CancelResponse.ACCEPT)
            self.create_service(TrackingStatus, "main_logic/tracking_status", self.status)

    def accept(self, request):
        if request.command == request.HANDSHAKE and not self.allow_handshake:
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def status(self, req, reply):
        self.queries.append(req)
        reply.status = "tracking"
        reply.visible = reply.turn_ready = True
        return reply

    def execute(self, goal):
        self.goals.append(goal.request)
        if goal.request.command == "start_tracking":
            goal.publish_feedback(ExecuteRequest.Feedback(text="Ищу цель."))
        if goal.request.command == "handshake":
            goal.publish_feedback(ExecuteRequest.Feedback(text="Протягиваю руку."))
        deadline = time.monotonic() + 8
        while not self.release.wait(0.01) and time.monotonic() < deadline:
            if goal.is_cancel_requested:
                goal.canceled()
                self.cancelled.set()
                return ExecuteRequest.Result(status="cancelled")
        if goal.request.target_name == "Неизвестный":
            goal.abort()
            return ExecuteRequest.Result(reason="unknown_label")
        goal.succeed()
        state = {"start_tracking": "tracking", "stop_tracking": "stopped",
                 "handshake": "completed"}
        return ExecuteRequest.Result(status=state[goal.request.command],
                                     settled=goal.request.command == "handshake",
                                     turn_ready=goal.request.command == "start_tracking")

    def image(self, view, color):
        buf = BytesIO()
        Image.new("RGB", (160, 120), color).save(buf, format="JPEG")
        msg = CompressedImage(format="rgb8; jpeg compressed bgr8", data=buf.getvalue())
        msg.header.stamp = self.get_clock().now().to_msg()
        self.cameras[view].publish(msg)
        return buf.getvalue()


@contextmanager
def graph(monkeypatch, with_logic=True, timeout=5.0, camera_args=None):
    rclpy.init()
    namespace = "bench_" + uuid4().hex
    node = VoiceDialog(namespace=namespace, cli_args=camera_args,
                       parameter_overrides=[Parameter("action_timeout_s", value=timeout)])
    peers = Peers(namespace, with_logic, cli_args=camera_args)
    bench = Bench(monkeypatch)
    executor = MultiThreadedExecutor(num_threads=3)
    executor.add_node(peers)
    with ThreadPoolExecutor(max_workers=2) as pool:
        peer = pool.submit(executor.spin)
        runtime = pool.submit(spin, node, bench.stop, bench.worker)
        try:
            until(lambda: peers.count_publishers("voice_dialog/events") == 1)
            until(lambda: all(p.get_subscription_count() for p in peers.cameras.values()))
            if with_logic:
                until(node.logic.actions.server_is_ready)
                until(node.logic.status.service_is_ready)
            yield node, peers, bench
        finally:
            bench.stop.set()
            peers.release.set()
            try:
                runtime.result(timeout=6)
            finally:
                executor.shutdown()
                peer.result(timeout=3)
                if peers.server:
                    peers.server.destroy()
                peers.destroy_node()
                node.destroy_node()
                rclpy.shutdown()


def test_dialog_over_dds(monkeypatch):
    with graph(monkeypatch) as (node, peers, bench):
        until(lambda: bench.standby)
        assert not bench.sockets
        ws = bench.activate()
        started = until(lambda: peers.events and peers.events[0])
        assert started.event == DialogEvent.STARTED
        assert ws.sent[0]["session"]["model"] == "gpt-live-1.1"
        assert ws.sent[0]["session"]["audio"]["output"]["voice"] == "cedar"
        assert b"".join(bench.played) == audio.load_prompt_audio("ack.wav")
        peers.release.clear()
        ws.inject("session.input_transcript.delta", delta="Здравствуйте!")
        greeting = ws.delegate("handshake")
        until(lambda: peers.goals)
        assert len(peers.goals) == 1
        assert peers.goals[0].command == "handshake" and not peers.goals[0].intent
        assert peers.goals[0].session_id == started.session_id

        # The external action has not finished. PCM in both directions must continue.
        count = len(ws.events("session.input_audio.append"))
        for index in range(2):
            ws.inject("session.input_transcript.delta", delta="Другой вопрос.")
            ws.inject("session.output_transcript.delta", delta="Ответ.")
            ws.inject("session.output_audio.delta", delta=base64.b64encode(PCM).decode())
            until(lambda: bench.played.count(PCM) == index + 1)
        until(lambda: len(ws.events("session.input_audio.append")) > count)
        assert len(bench.sockets) == 1
        assert not peers.release.is_set()
        peers.release.set()
        assert ws.result(greeting)["settled"]
        until(lambda: not node.logic.pending)

        start = ws.delegate("start_tracking", target_name="Громовой")
        assert ws.result(start)["turn_ready"]
        assert peers.goals[-1].target_name == "Громовой"
        assert ws.result(ws.delegate("tracking_status"))["visible"]
        until(lambda: len(ws.events("session.commentary.append")) == 2)
        assert ws.events("session.commentary.append")[1]["content"] == "Ищу цель."
        for session in ("wrong", started.session_id, started.session_id):
            peers.notices.publish(DialogNotice(session_id=session, event_id="n1", text="Цель видна."))
        until(lambda: len(ws.events("session.commentary.append")) == 3)

        images = [peers.image("front", "red"), peers.image("down", "blue")]
        until(lambda: len(node.scene.frames) == 2)
        parts = ws.result(ws.delegate("inspect_scene"))
        assert json.loads(parts[0]["text"])["views"] == ["front", "down"]
        assert [base64.b64decode(parts[i]["image_url"].split(",")[1]) for i in (2, 4)] == images
        assert [g.command for g in peers.goals] == ["handshake", "start_tracking"]
        assert ws.result(ws.delegate("stop_tracking"))["status"] == "stopped"
        assert ws.connected
        assert len(ws.events("session.commentary.append")) == 3
        ws.delegate("end_dialog")
        until(lambda: bench.standby == 2)
        until(lambda: len(peers.events) == 2)
        assert [(e.event, e.reason) for e in peers.events] == [
            (DialogEvent.STARTED, ""), (DialogEvent.ENDED, "end_dialog")]
        assert ws.closed.is_set()
        assert len(ws.events("session.close")) == 1
        assert b"".join(bench.played).endswith(audio.load_prompt_audio("goodbye.wav"))


def test_mainlogic_contract_for_one_conversation(monkeypatch):
    """Observe the four goals and the separate query from the server side."""
    with graph(monkeypatch) as (_, peers, bench):
        ws = bench.activate()
        started = until(lambda: peers.events and peers.events[0])
        assert started.event == DialogEvent.STARTED and started.session_id

        ws.inject("session.input_transcript.delta", delta="Привет!")
        assert ws.result(ws.delegate("handshake"))["settled"]
        ws.inject("session.input_transcript.delta", delta="Теперь пожми мне руку.")
        assert ws.result(ws.delegate("handshake"))["status"] == "completed"
        assert ws.result(ws.delegate("start_tracking", target_name=None))["turn_ready"]
        assert ws.result(ws.delegate("tracking_status"))["visible"]
        assert ws.result(ws.delegate("stop_tracking"))["status"] == "stopped"
        assert ws.connected and len(peers.events) == 1

        ws.delegate("end_dialog")
        until(lambda: len(peers.events) == 2)
        ended = peers.events[-1]
        assert (ended.event, ended.session_id) == (DialogEvent.ENDED, started.session_id)
        assert [q.session_id for q in peers.queries] == [started.session_id]
        assert all(g.session_id == started.session_id for g in peers.goals)
        assert [(g.command, g.intent, g.target_name) for g in peers.goals] == [
            ("handshake", "", ""),
            ("handshake", "", ""),
            ("start_tracking", "", ""),
            ("stop_tracking", "", ""),
        ]


@contextmanager
def shared_inputs(monkeypatch, with_logic=True):
    """Wait for each real DDS callback before advancing the observation clock."""
    seen = queue.Queue()
    receive = VoiceDialog._rector
    clock = 0.0

    def observe(node, msg):
        receive(node, msg)
        seen.put(msg.data)

    monkeypatch.setattr(VoiceDialog, "_rector", observe)
    monkeypatch.setattr("g1_voice_dialog.node.monotonic", lambda: clock)
    front = "/camera/webcam/image_raw/compressed"
    down = "/camera/camera/color/image_raw/compressed"
    args = ["--ros-args", "-r", f"cv/front/image_raw/compressed:={front}",
            "-r", f"cv/down/image_raw/compressed:={down}", "-r", "cv/is_rector:=/cv/is_rector"]
    with graph(monkeypatch, with_logic=with_logic, camera_args=args) as (node, peers, bench):
        assert [p.topic_name for p in peers.cameras.values()] == [front, down]
        assert node.count_subscribers(front) == node.count_subscribers(down) == 1
        until(peers.rector.get_subscription_count)
        assert peers.rector.topic_name == "/cv/is_rector"

        def frame(value, at=None):
            nonlocal clock
            clock = clock + 0.1 if at is None else at
            peers.rector.publish(Bool(data=value))
            assert seen.get(timeout=5) == value

        yield node, peers, bench, frame


def test_rector_ignores_standby_and_resets_on_new_conversation(monkeypatch):
    with shared_inputs(monkeypatch) as (_, peers, bench, frame):
        frame(True)
        assert not bench.sockets and not peers.events
        for session_count in (1, 2):
            ws = bench.activate()
            frame(False)
            assert not ws.events("session.commentary.append")
            frame(True)
            hint, = until(lambda: ws.events("session.commentary.append"))
            assert hint["content"] == "В кадре появился ректор МФТИ."
            assert hint["delegation_id"] is None
            for visible in (True, False, True):
                frame(visible)
            assert ws.result(ws.delegate("tracking_status"))["visible"]
            assert len(ws.events("session.commentary.append")) == 1
            assert not peers.goals
            ws.delegate("end_dialog")
            until(lambda: bench.standby == session_count + 1)
            until(lambda: len(peers.events) == 2 * session_count)
            frame(True)
            assert ws.closed.is_set() and len(bench.sockets) == session_count


def test_shared_images_and_presence_changes_in_one_conversation(monkeypatch):
    with shared_inputs(monkeypatch, with_logic=False) as (node, peers, bench, frame):
        ws = bench.activate()

        def hints():
            return [event["content"] for event in ws.events("session.commentary.append")]

        frame(True)
        until(hints)
        frame(False, at=1)
        frame(False, at=2)
        frame(True, at=2.5)
        assert hints() == ["В кадре появился ректор МФТИ."]
        assert not ws.events("response.create") and not ws.events("response.item.create")

        sent = [peers.image("front", "red"), peers.image("down", "blue")]
        until(lambda: len(node.scene.frames) == 2)
        parts = ws.result(ws.delegate("inspect_scene"))
        assert [base64.b64decode(parts[i]["image_url"].split(",")[1]) for i in (2, 4)] == sent
        until(lambda: ws.events("response.create"))
        for now in (3, 4, 9, 10, 10.9):
            frame(False, at=now)
        assert len(hints()) == 1
        frame(False, at=11)
        until(lambda: len(hints()) == 2)
        frame(False, at=12)
        frame(True)
        until(lambda: len(hints()) == 3)
        frame(True)
        assert hints() == ["В кадре появился ректор МФТИ.",
                           "Ректор МФТИ больше не виден в кадре.",
                           "Ректор МФТИ снова появился в кадре."]
        # Only the requested inspection triggers a model response.
        assert len(ws.events("response.create")) == 1
        assert len(ws.events("response.item.create")) == 1
        assert not peers.goals
        ws.delegate("end_dialog")
        until(lambda: bench.standby == 2)


def test_handshake_feedback_speech_result_rejection_and_cancellation(monkeypatch):
    with graph(monkeypatch) as (node, peers, bench):
        ws = bench.activate()
        peers.release.clear()
        ws.inject("session.input_transcript.delta", delta="Давайте пожмём руки.")
        uid = ws.delegate("handshake")
        notice = until(lambda: ws.events("session.commentary.append"))
        assert notice[0]["content"] == "Протягиваю руку."
        assert not ws.events("response.item.create")
        assert len(peers.goals) == 1
        goal = peers.goals[0]
        assert goal.session_id == node.current.id and goal.command == "handshake"
        assert not goal.intent and not goal.target_name
        before = len(ws.events("session.input_audio.append"))
        ws.inject("session.output_audio.delta", delta=base64.b64encode(PCM).decode())
        until(lambda: PCM in bench.played and len(ws.events("session.input_audio.append")) > before)
        peers.release.set()
        result = ws.result(uid)
        assert result["status"] == "completed" and result["settled"]
        peers.allow_handshake = False
        ws.inject("session.input_transcript.delta", delta="Ещё раз пожмём руки?")
        assert ws.result(ws.delegate("handshake"))["status"] == "rejected"
        assert len(peers.goals) == 1 and ws.connected
        peers.allow_handshake = True
        peers.release.clear()
        ws.inject("session.input_transcript.delta", delta="Теперь пожми мне руку.")
        ws.delegate("handshake")
        until(lambda: len(peers.goals) == 2)
        ws.delegate("end_dialog")
        assert peers.cancelled.wait(2)
        until(lambda: bench.standby == 2)
        assert len(bench.sockets) == 1 and ws.closed.is_set()


def test_handshake_without_mainlogic_does_not_close_the_dialogue(monkeypatch):
    with graph(monkeypatch, with_logic=False) as (_, peers, bench):
        ws = bench.activate()
        assert ws.result(ws.delegate("handshake"))["status"] == "main_logic_unavailable"
        assert not peers.goals and ws.connected
        ws.delegate("end_dialog")
        until(lambda: bench.standby == 2)


def test_missing_peers_and_sixty_seconds_of_silence(monkeypatch):
    with graph(monkeypatch, with_logic=False) as (_, peers, bench):
        ws = bench.activate()
        for name, args in [("start_tracking", {"target_name": None}), ("tracking_status", {}),
                           ("handshake", {})]:
            assert ws.result(ws.delegate(name, **args))["status"] == "main_logic_unavailable"
        assert ws.result(ws.delegate("inspect_scene"))["status"] == "camera_unavailable"
        # Move the application clock only. Keep ROS and the mock transport alive.
        for _ in range(3):
            bench.now += 19
            ws.inject("session.output_audio.delta", delta="")
            time.sleep(0.05)
        bench.now += 2.9
        time.sleep(0.04)
        assert ws.connected
        bench.now += 0.1
        until(lambda: bench.standby == 2)
        until(lambda: len(peers.events) == 2)
        assert peers.events[1].reason == "silence"
        assert ws.closed.is_set()
        assert b"".join(bench.played).endswith(audio.load_prompt_audio("goodbye.wav"))
        second = bench.activate()
        assert second is not ws and second.connected
        until(lambda: len(peers.events) == 3)
        assert peers.events[0].session_id != peers.events[2].session_id
        second.delegate("end_dialog")
        until(lambda: second.closed.is_set())


def test_error_timeout_and_end_cancel_only_this_session(monkeypatch):
    with graph(monkeypatch, timeout=0.4) as (_, peers, bench):
        ws = bench.activate()
        failed = ws.delegate("start_tracking", target_name="Неизвестный")
        assert ws.result(failed) == {"status": "failed", "reason": "unknown_label"}
        peers.release.clear()
        delayed = ws.delegate("start_tracking", target_name=None)
        assert ws.result(delayed)["status"] == "main_logic_timeout"
        assert peers.cancelled.wait(2)
        peers.cancelled.clear()
        ws.delegate("handshake")
        until(lambda: len(peers.goals) == 3)
        ws.delegate("end_dialog")
        assert peers.cancelled.wait(2)
        until(lambda: bench.standby == 2)
        assert ws.closed.is_set()


def test_reconnect_keeps_session_without_restarting_an_external_action(monkeypatch):
    with graph(monkeypatch) as (_, peers, bench):
        first = bench.activate()
        until(peers.rector.get_subscription_count)
        peers.rector.publish(Bool(data=True))
        until(lambda: first.events("session.commentary.append"))
        first.inject("session.input_transcript.delta", delta="Помогите мне.")
        peers.release.clear()
        first.delegate("start_tracking", target_name=None)
        until(lambda: peers.goals)
        first.inject("session.closed", reason="connection_lost")
        until(lambda: len(bench.sockets) == 2)
        second = bench.sockets[-1]
        until(lambda: second.events("session.input_audio.append"))
        assert first.closed.is_set()
        assert second.sent[0]["session"]["input"][0]["content"][0]["text"] == "Помогите мне."
        peers.release.set()
        peers.rector.publish(Bool(data=True))
        assert second.result(second.delegate("tracking_status"))["status"] == "tracking"
        assert not any("ректор МФТИ" in m["content"] for m in second.events("session.commentary.append"))
        assert not peers.cancelled.is_set()
        assert len(peers.events) == len(peers.goals) == 1
        assert len(second.events("response.item.create")) == 1
        second.delegate("end_dialog")
        until(lambda: bench.standby == 2)
        assert second.closed.is_set()


def test_operator_shutdown_cancels_pending_goal(monkeypatch):
    with graph(monkeypatch) as (_, peers, bench):
        ws = bench.activate()
        peers.release.clear()
        direct = ws.delegate("handshake")
        until(lambda: peers.goals)
        assert not ws.events("response.item.create")
        peers.release.set()
        assert ws.result(direct)["settled"] is True
        peers.release.clear()
        ws.delegate("start_tracking", target_name=None)
        until(lambda: len(peers.goals) == 2)
        bench.stop.set()
        assert peers.cancelled.wait(2)
        until(lambda: len(peers.events) == 2)
        assert peers.events[1].reason == "shutdown"
        until(lambda: ws.closed.is_set())
        assert not b"".join(bench.played).endswith(audio.load_prompt_audio("goodbye.wav"))


def test_transport_error_has_no_private_details(monkeypatch):
    with graph(monkeypatch, with_logic=False) as (_, peers, bench):
        ws = bench.activate()
        ws.inject("error", error={"code": "private text"})
        until(lambda: bench.standby == 2)
        until(lambda: len(peers.events) == 3)
        assert [e.event for e in peers.events] == [
            DialogEvent.STARTED, DialogEvent.ERROR, DialogEvent.ENDED]
        assert peers.events[1].reason == "RuntimeError"
        assert peers.events[2].reason == "error"
        assert ws.closed.is_set()
