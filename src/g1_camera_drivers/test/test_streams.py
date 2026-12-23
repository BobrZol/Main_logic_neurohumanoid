"""Local DDS test with controlled inputs. No device files or Unitree SDK."""
from io import BytesIO
import os
import signal
from threading import Thread
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import rclpy
from PIL import Image
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CompressedImage

from g1_camera_drivers.capture import Capture
from g1_camera_drivers.webcam import WebCamera, main

FRONT = "/camera/webcam/image_raw/compressed"
DOWN = "/camera/camera/color/image_raw/compressed"


def jpeg(color):
    data = BytesIO()
    Image.new("RGB", (160, 120), color).save(data, format="JPEG")
    return data.getvalue()


class Input(Capture):
    def start(self, *args):
        pass

    def send(self, data):
        self.latest = (self.clock(), data)
        self.notify()


def test_bad_mjpeg_between_two_frames_keeps_the_same_publisher():
    """Use a pipe in place of FFmpeg, with the production reader and ROS callback."""
    rclpy.init(args=[])
    camera = WebCamera()
    reader = Node("frame_reader")
    received = []
    reader.create_subscription(CompressedImage, FRONT, received.append, qos_profile_sensor_data)
    executor = SingleThreadedExecutor()
    executor.add_node(camera)
    executor.add_node(reader)
    source = camera.source
    read_fd, write_fd = os.pipe()
    source.process = SimpleNamespace(stdout=os.fdopen(read_fd, "rb"), poll=lambda: 0)
    source.thread = Thread(target=source._read)

    def wait_for(predicate):
        deadline = monotonic() + 4
        while not predicate() and monotonic() < deadline:
            executor.spin_once(timeout_sec=0.03)
        assert predicate()

    def write(frame):
        pipe.write(b"--ffmpeg\r\nContent-Length: %d\r\n\r\n" % len(frame) + frame + b"\r\n")
        pipe.flush()

    try:
        with os.fdopen(write_fd, "wb") as pipe:
            source.thread.start()
            wait_for(lambda: camera.output.get_subscription_count() == 1)
            first, last = jpeg("red"), jpeg("blue")
            for _ in range(5):  # Four warm-up frames and the first visible frame.
                write(first)
            wait_for(lambda: len(received) == 1)
            write(first[:-2])
            write(last[2:])
            wait_for(lambda: source.dropped == 2)
            assert len(received) == 1
            write(last)
            wait_for(lambda: len(received) == 2)
            assert [bytes(m.data) for m in received] == [first, last]
            assert received[0].header.stamp != received[1].header.stamp
            assert source.thread.is_alive() and source.error is None
            source.stopping.set()
    finally:
        executor.shutdown()
        camera.destroy_node()
        reader.destroy_node()
        rclpy.try_shutdown()


def test_second_launch_interrupt_cannot_abort_camera_release():
    def interrupt(*_):
        raise KeyboardInterrupt

    def release():
        signal.raise_signal(signal.SIGINT)
        released.append(True)

    released = []
    previous = signal.signal(signal.SIGINT, interrupt)
    try:
        with patch("g1_camera_drivers.webcam.rclpy") as ros, \
                patch("g1_camera_drivers.webcam.WebCamera") as driver:
            ros.spin.side_effect = KeyboardInterrupt
            driver.return_value.destroy_node.side_effect = release
            main([])
            assert released == [True]
            assert signal.getsignal(signal.SIGINT) == interrupt
            ros.try_shutdown.assert_called_once()
    finally:
        signal.signal(signal.SIGINT, previous)


@pytest.mark.parametrize("disconnect", ["webcam", "realsense"])
def test_two_consumers_latest_only_and_independent_failure(disconnect):
    rclpy.init(args=[])
    camera = WebCamera(source=Input)
    first, second = Node("reader_a"), Node("reader_b")
    rs = Node("depth_driver_fixture")
    executor = SingleThreadedExecutor()

    def until(check):
        deadline = monotonic() + 4
        while not check() and monotonic() < deadline:
            executor.spin_once(timeout_sec=0.03)
        assert check()

    try:
        for node in (camera, first, second, rs):
            executor.add_node(node)
        camera.start()
        down = rs.create_publisher(CompressedImage, DOWN, qos_profile_sensor_data)
        a, b, d = [], [], []
        reader = first.create_subscription(CompressedImage, FRONT, a.append, qos_profile_sensor_data)
        second.create_subscription(CompressedImage, FRONT, b.append, qos_profile_sensor_data)
        second.create_subscription(CompressedImage, DOWN, d.append, qos_profile_sensor_data)
        until(lambda: camera.output.get_subscription_count() == 2 and down.get_subscription_count())
        front_data, bottom_data = jpeg("red"), jpeg("blue")
        camera.source.send(jpeg("white"))
        camera.source.send(front_data)
        msg = CompressedImage(format="jpeg", data=bottom_data)
        msg.header.stamp = rs.get_clock().now().to_msg()
        down.publish(msg)
        until(lambda: a and b and d)
        assert len(a) == len(b) == 1
        assert bytes(a[0].data) == bytes(b[0].data) == front_data
        assert a[0].header == b[0].header and a[0].header.frame_id == "webcam_color_optical_frame"
        assert bytes(d[0].data) == bottom_data
        old_stamp = rclpy.time.Time.from_msg(b[0].header.stamp).nanoseconds
        assert 0 < camera.get_clock().now().nanoseconds - old_stamp < 10**9
        first.destroy_subscription(reader)
        until(lambda: camera.output.get_subscription_count() == 1)
        camera.source.send(jpeg("yellow"))
        until(lambda: len(b) == 2)
        assert len(a) == 1
        assert rclpy.time.Time.from_msg(b[-1].header.stamp).nanoseconds > old_stamp
        assert camera.source.take() is None

        if disconnect == "webcam":
            camera.destroy_publisher(camera.output)
            msg.header.stamp = rs.get_clock().now().to_msg()
            down.publish(msg)
            until(lambda: len(d) == 2)
            assert d[-1].header.stamp == msg.header.stamp and len(b) == 2
        else:
            rs.destroy_publisher(down)
            camera.source.send(jpeg("green"))
            until(lambda: len(b) == 3)
            assert len(d) == 1
    finally:
        executor.shutdown()
        for node in (camera, first, second, rs):
            node.destroy_node()
        rclpy.try_shutdown()
