"""Publish new front frames once, regardless of the number of readers."""
import signal
import subprocess

import rclpy
from rcl_interfaces.msg import ParameterDescriptor
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
from sensor_msgs.msg import CompressedImage

from .capture import Capture, WEBCAM


class WebCamera(Node):
    def __init__(self, *, source=Capture, **kwargs):
        super().__init__("webcam_driver", **kwargs)
        self.device = self._setting("device", WEBCAM)
        self.width = self._setting("width", 2592)
        self.height = self._setting("height", 1944)
        self.fps = self._setting("fps", 30)
        self.frame_id = self._setting("frame_id", "webcam_color_optical_frame")
        if min(self.width, self.height, self.fps) <= 0 or not self.frame_id.strip():
            raise ValueError("Проверьте размеры, частоту и frame_id WebCamera")
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                         durability=DurabilityPolicy.VOLATILE)
        self.output = self.create_publisher(CompressedImage, "camera/webcam/image_raw/compressed", qos)
        ready = self.create_guard_condition(self.publish_latest)
        self.source = source(self.get_clock().now, ready.trigger)

    def _setting(self, name, default):
        return self.declare_parameter(name, default, ParameterDescriptor(read_only=True)).value

    def start(self):
        self.source.start(self.device, self.width, self.height, self.fps)
        self.get_logger().info(f"WebCamera → {self.output.topic_name}")

    def publish_latest(self):
        frame = self.source.take()
        if frame is None:
            return
        stamp, data = frame
        msg = CompressedImage(format="jpeg", data=data)
        msg.header.stamp = stamp.to_msg()
        msg.header.frame_id = self.frame_id
        self.output.publish(msg)

    def destroy_node(self):
        self.source.close()
        return super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = WebCamera()
        node.start()
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except (OSError, EOFError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"WebCamera: {exc}") from exc
    finally:
        # The terminal and ros2 launch can both deliver SIGINT. Finish reaping
        # FFmpeg once shutdown has started, even if the second signal arrives.
        previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            if node is not None:
                node.destroy_node()
        finally:
            signal.signal(signal.SIGINT, previous)
            rclpy.try_shutdown()
