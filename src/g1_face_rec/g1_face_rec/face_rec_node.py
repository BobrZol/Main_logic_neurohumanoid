"""Single ROS subscriber with a depth-one queue. FaceEngine owns the tracker."""
import math
from pathlib import Path

import cv2
import rclpy
from face_rec import FaceEngine, FaceRecConfig
from rcl_interfaces.msg import ParameterDescriptor
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import CompressedImage
from std_msgs.msg import Bool, String

from g1_face_rec_interfaces.msg import FaceArray
from .observations import observations

INPUT = "camera/webcam/image_raw/compressed"
MODELS = str(Path.home() / ".local/share/g1-face-rec/models")
RECTOR_LABEL = "Дмитрий Викторович Ливанов"


class FaceRecNode(Node):
    def __init__(self, *, engine_factory=FaceEngine, **kwargs):
        super().__init__("face_rec", **kwargs)
        models = Path(self._setting("models_dir", MODELS)).expanduser()
        self.rector_label = self._setting("rector_label", RECTOR_LABEL).strip()
        db = self._setting("faces_db_path", "").strip()
        db_path = Path(db).expanduser() if db else None
        if db_path is not None and not db_path.is_file():
            raise FileNotFoundError(f"Файл базы не найден: {db_path}")
        hfov = self._setting("hfov_deg", 65.0)
        age = self._setting("max_age_s", 1.0)
        if not 0 < hfov < 180 or not math.isfinite(age) or age <= 0:
            raise ValueError("Укажите 0 < hfov_deg < 180 и положительный max_age_s")
        self.max_age_ns = int(age * 1e9)
        self.engine = engine_factory(FaceRecConfig.create(
            models_dir=models, faces_db_path=db_path, hfov_deg=hfov, auto_download=False))
        self.output = self.create_publisher(FaceArray, "cv/faces", 1)
        self.is_rector = self.create_publisher(Bool, "cv/is_rector", 1)
        self.errors = self.create_publisher(String, "cv/error", 10)
        self.last_stamp = 0
        self.last_error = None
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                         durability=DurabilityPolicy.VOLATILE)
        self.input = self.create_subscription(CompressedImage, INPUT, self.on_image, qos)
        if db_path is None:
            self.get_logger().info("База не указана. Все лица получат метки гостей.")
        self.get_logger().info(f"{self.input.topic_name} → {self.output.topic_name}")

    def _setting(self, name, default):
        return self.declare_parameter(name, default, ParameterDescriptor(read_only=True)).value

    def _error(self, code):
        if self.last_error != code:
            text = f"face_rec: {code}"
            self.get_logger().warning(text)
            self.errors.publish(String(data=text))
            self.last_error = code

    def on_image(self, message):
        stamp = message.header.stamp
        stamp_ns = stamp.sec * 10**9 + stamp.nanosec
        now = self.get_clock().now().nanoseconds
        if stamp_ns <= 0 or not 0 <= now - stamp_ns <= self.max_age_ns:
            self._error("invalid_or_stale_stamp")
            return
        if stamp_ns <= self.last_stamp <= now:
            return
        self.last_stamp = stamp_ns
        try:
            result = observations(self.engine, message, stamp_ns)
        except (ValueError, RuntimeError, cv2.error) as error:
            self._error(f"frame_failed ({type(error).__name__})")
            return
        # A long inference must never make an old observation appear current.
        if not 0 <= self.get_clock().now().nanoseconds - stamp_ns <= self.max_age_ns:
            self._error("stale_result")
            return
        self.last_error = None
        self.output.publish(result)
        # Both outputs describe this frame. Never replay presence after an error.
        present = any(face.is_known and face.identity == self.rector_label
                      for face in result.faces)
        self.is_rector.publish(Bool(data=present))


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = FaceRecNode()
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except (OSError, ValueError, RuntimeError, cv2.error) as exc:
        raise SystemExit(f"face_rec: {exc}") from exc
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.try_shutdown()
