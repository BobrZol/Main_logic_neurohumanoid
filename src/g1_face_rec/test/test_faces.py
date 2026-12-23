"""Exercise ROS serialization and the upstream FaceEngine, optionally with ONNX."""
import math
import os
from pathlib import Path
from time import monotonic

import cv2
import numpy as np
import pytest
import rclpy
from face_rec import FaceDatabase, FaceEngine, FaceModelBackend
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CompressedImage
from std_msgs.msg import Bool, String

from g1_face_rec.face_rec_node import FaceRecNode, RECTOR_LABEL
from g1_face_rec.gallery import from_photos, save_new
from g1_face_rec_interfaces.msg import FaceArray


class Detections(FaceModelBackend):
    """Only the model is substituted. Recognition and temporal filtering are real."""
    def __init__(self):
        self.items = []
        self.calls = 0
        self.detect_shape = None
        self.embedding_shape = None

    def detect_raw(self, image):
        self.calls += 1
        self.detect_shape = image.shape
        detections = []
        for x, column in self.items:
            descriptor = np.zeros(128, dtype=np.float32)
            descriptor[column] = 1
            points = np.float32([[x + 15, 70], [x + 45, 70], [x + 30, 85],
                                 [x + 18, 98], [x + 42, 98]])
            detections.append(((x, 50, 60, 70), 0.96, points, descriptor))
        return detections

    def extract_embedding(self, image, detection):
        self.embedding_shape = image.shape
        return detection.backend_payload


class Bench:
    def __init__(self, node=None):
        self.node = node if node is not None else self.controlled_node()
        self.peer = Node("face_test")
        self.output, self.errors, self.flags = [], [], []
        self.source = self.peer.create_publisher(
            CompressedImage, "/camera/webcam/image_raw/compressed", qos_profile_sensor_data)
        self.peer.create_subscription(FaceArray, "/cv/faces", self.output.append, 1)
        self.peer.create_subscription(Bool, "/cv/is_rector", self.flags.append, 1)
        self.peer.create_subscription(String, "/cv/error", self.errors.append, 10)
        self.executor = SingleThreadedExecutor()
        self.executor.add_node(self.peer)
        self.executor.add_node(self.node)
        self.wait(lambda: self.source.get_subscription_count() and
                  self.node.output.get_subscription_count() and self.node.errors.get_subscription_count()
                  and self.node.is_rector.get_subscription_count())

    def controlled_node(self):
        self.model = Detections()
        db = FaceDatabase(None)
        db.names = ["Тест", RECTOR_LABEL]
        db.embeddings = np.eye(128, dtype=np.float32)[[0, 2]]
        return FaceRecNode(engine_factory=lambda cfg: FaceEngine(cfg, self.model, db))

    def wait(self, check):
        deadline = monotonic() + 4
        while not check() and monotonic() < deadline:
            self.executor.spin_once(timeout_sec=0.03)
        assert check()

    def frame(self, image=None):
        if image is None:
            image = np.zeros((240, 320, 3), dtype=np.uint8)
        msg = CompressedImage(format="jpeg", data=cv2.imencode(".jpg", image)[1].tobytes())
        msg.header.stamp = self.peer.get_clock().now().to_msg()
        msg.header.frame_id = "webcam_color_optical_frame"
        return msg

    def observe(self, items):
        self.model.items = items
        return self.send_image(np.zeros((240, 320, 3), dtype=np.uint8))

    def send_image(self, image):
        msg = self.frame(image)
        count = len(self.output)
        self.source.publish(msg)
        self.wait(lambda: len(self.output) > count and len(self.flags) > count)
        result = self.output[-1]
        assert result.header == msg.header
        assert (result.height, result.width) == image.shape[:2]
        assert self.flags[-1].data == any(
            face.is_known and face.identity == self.node.rector_label for face in result.faces)
        return result.faces

    def close(self):
        self.executor.shutdown()
        self.node.destroy_node()
        self.peer.destroy_node()


@pytest.fixture
def bench():
    rclpy.init(args=[])
    test = Bench()
    try:
        yield test
    finally:
        test.close()
        rclpy.try_shutdown()


def test_empty_known_unknown_and_multiple(bench):
    assert not bench.observe([])
    assert bench.model.detect_shape == (240, 320, 3)
    known, = bench.observe([(40, 0)])
    assert known.is_known and known.identity == "Тест" and known.guest_id == 0
    assert list(known.bbox) == [40, 50, 60, 70]
    assert known.azimuth_rad > 0 and known.elevation_rad > 0
    assert known.similarity == pytest.approx(1.0)
    guest, = bench.observe([(220, 1)])
    assert not guest.is_known and guest.guest_id == 1 and guest.azimuth_rad < 0
    assert not bench.observe([])
    a, b = bench.observe([(220, 1), (40, 0)])
    assert a.is_known and not b.is_known and a.track_id == known.track_id
    assert len(b.landmarks) == 10 and b.confidence == pytest.approx(0.96)
    # The library's guest counter is frame-local. Never deduplicate by track_id.
    assert a.track_id == b.track_id
    assert not hasattr(a, "distance_proxy_px")
    assert not bench.errors


def test_rector_flag_is_per_frame_and_does_not_select_a_target(bench):
    for detections in ([(40, 2)], [(40, 0), (120, 1), (200, 2)], [(40, 0)], [(40, 1)], []):
        assert len(bench.observe(detections)) == len(detections)
    assert [flag.data for flag in bench.flags] == [True, True, False, False, False]
    assert bench.model.calls == len(bench.flags)


@pytest.mark.parametrize("source, working", [
    ((2592, 1944), (640, 480)),
    ((1920, 1080), (640, 360)),
    ((1001, 1501), (320, 480)),
    ((640, 480), (640, 480)),
])
def test_source_coordinates_and_angles_after_resize(bench, source, working):
    width, height = source
    work_w, work_h = working
    sx, sy = width / work_w, height / work_h
    image = np.zeros((height, width, 3), dtype=np.uint8)
    assert not bench.send_image(image)
    bench.model.items = [(40, 0), (work_w - 100, 1)]
    known, guest = bench.send_image(image)
    assert bench.model.calls == 2
    assert bench.model.detect_shape == bench.model.embedding_shape == (work_h, work_w, 3)
    assert known.is_known and not guest.is_known
    focal = (width / 2) / math.tan(math.radians(65.0) / 2)
    for face, x in [(known, 40), (guest, work_w - 100)]:
        assert list(face.bbox) == pytest.approx([x * sx, 50 * sy, 60 * sx, 70 * sy])
        cx, cy = (x + 30) * sx, 70 * sy
        assert list(face.face_center) == pytest.approx([cx, cy])
        expected = [(x + 15) * sx, 70 * sy, (x + 45) * sx, 70 * sy,
                    (x + 30) * sx, 85 * sy, (x + 18) * sx, 98 * sy,
                    (x + 42) * sx, 98 * sy]
        assert list(face.landmarks) == pytest.approx(expected)
        azimuth = math.atan2(width / 2 - cx, focal)
        elevation = math.atan2(height / 2 - cy, focal)
        assert face.raw_azimuth_rad == pytest.approx(azimuth)
        assert face.raw_elevation_rad == pytest.approx(elevation)
        assert face.azimuth_rad == pytest.approx(azimuth)
        assert face.elevation_rad == pytest.approx(elevation)
    assert not bench.errors


def test_motion_keeps_filter_history_and_current_pixel_positions(bench):
    image = np.zeros((1944, 2592, 3), dtype=np.uint8)
    bench.model.items = [(40, 0)]
    first, = bench.send_image(image)
    bench.model.items = [(540, 0)]
    second, = bench.send_image(image)
    assert first.is_known and first.track_id == second.track_id
    assert first.raw_azimuth_rad > 0 > second.raw_azimuth_rad
    assert second.raw_azimuth_rad < second.azimuth_rad < first.azimuth_rad
    assert second.face_center[0] == pytest.approx(570 * 2592 / 640)


def test_bad_input_never_replays_previous_faces(bench):
    bench.observe([(40, 0)])
    stale = bench.frame()
    stale.header.stamp.sec -= 5
    bench.source.publish(stale)
    bench.wait(lambda: len(bench.errors) == 1)
    assert "stale" in bench.errors[0].data
    corrupt = bench.frame()
    corrupt.data = b"bad"
    bench.source.publish(corrupt)
    bench.wait(lambda: len(bench.errors) == 2)
    assert len(bench.output) == 1 and bench.model.calls == 1
    assert not bench.observe([])


def test_empty_frame_and_camera_errors_are_distinct_on_dds(bench):
    """Two subscribers can distinguish a new empty observation from failed input."""
    known, = bench.observe([(40, 2)])
    assert known.is_known and bench.flags[-1].data

    def send_corrupt():
        msg = bench.frame()
        msg.data = b"bad"
        bench.source.publish(msg)
        stamp = msg.header.stamp
        bench.wait(lambda: bench.node.last_stamp == stamp.sec * 10**9 + stamp.nanosec)

    send_corrupt()
    bench.wait(lambda: len(bench.errors) == 1)
    send_corrupt()
    assert not bench.observe([])
    assert len(bench.errors) == 1  # Same fault, reported once until recovery.
    send_corrupt()
    bench.wait(lambda: len(bench.errors) == 2)
    guest, = bench.observe([(180, 1)])
    assert not guest.is_known
    assert [len(msg.faces) for msg in bench.output] == [1, 0, 1]
    assert [msg.data for msg in bench.flags] == [True, False, False]
    assert all(msg.data.startswith("face_rec: frame_failed") for msg in bench.errors)


def test_duplicate_and_out_of_order_stamps(bench):
    first, second = bench.frame(), bench.frame()
    bench.node.on_image(second)
    bench.node.on_image(second)
    bench.node.on_image(first)
    assert bench.model.calls == 1


def test_missing_explicit_database_is_an_error(tmp_path):
    rclpy.init(args=[])
    try:
        with pytest.raises(FileNotFoundError):
            FaceRecNode(parameter_overrides=[Parameter("faces_db_path", value=str(tmp_path / "missing.npz"))])
    finally:
        rclpy.try_shutdown()


@pytest.mark.skipif(not os.environ.get("G1_FACE_TEST_ASSETS"), reason="requires local test models")
def test_real_models_and_temporary_gallery(tmp_path):
    """Run YuNet and SFace on the scikit-image fixture. No user database or camera."""
    assets = Path(os.environ["G1_FACE_TEST_ASSETS"])
    sample = cv2.imread(str(assets / "astronaut.png"))
    assert sample is not None
    rclpy.init(args=[])
    options = [Parameter("models_dir", value=str(assets))]
    try:
        # A guest label that happens to match the parameter is not a known identity.
        anonymous = Bench(FaceRecNode(parameter_overrides=options + [
            Parameter("rector_label", value="Guest_1")]))
        try:
            assert not anonymous.send_image(np.zeros_like(sample))
            visitor, = anonymous.send_image(sample)
            assert not visitor.is_known and visitor.guest_id > 0
            assert not anonymous.flags[-1].data
            vision = anonymous.node.engine.vision
            face, = vision.detect(sample).accepted
            marker = vision.extract_embedding(sample, face)
        finally:
            anonymous.close()
        gallery = tmp_path / "test.npz"
        np.savez(gallery, names=np.array(["Тест"]), embeddings=np.array([marker]))
        options.append(Parameter("faces_db_path", value=str(gallery)))
        options.append(Parameter("rector_label", value="Тест"))
        registered = Bench(FaceRecNode(parameter_overrides=options))
        try:
            known, = registered.send_image(sample)
            assert known.is_known and known.identity == "Тест"
            assert registered.flags[-1].data
            # A different scene. Either copy can inherit the known identity,
            # so start its angle filter without the previous single-face pose.
            registered.node.engine.reset()
            faces = registered.send_image(np.hstack((sample, sample)))
            assert len(faces) == 2
            assert any(o.azimuth_rad < 0 for o in faces)
            assert any(o.azimuth_rad > 0 for o in faces)
            assert any(o.raw_azimuth_rad < 0 for o in faces)
            assert any(o.raw_azimuth_rad > 0 for o in faces)
            # Same field of view as the G1 WebCamera. Each face must map
            # back into its own half of the source after the 4.05x reduction.
            frame = np.zeros((1944, 2592, 3), dtype=np.uint8)
            pair = np.hstack((sample, sample))
            frame[324:1620] = cv2.resize(pair, (2592, 1296))
            faces = registered.send_image(frame)
            assert len(faces) == 2 and any(f.is_known for f in faces)
            left, right = sorted(faces, key=lambda f: f.face_center[0])
            assert 0 < left.face_center[0] < 1296 < right.face_center[0] < 2592
            assert 324 < left.face_center[1] < 1620
            assert right.face_center[0] - left.face_center[0] == pytest.approx(1296, abs=40)
            assert not registered.errors
        finally:
            registered.close()
    finally:
        rclpy.try_shutdown()


@pytest.mark.skipif(not all(os.environ.get(key) for key in
                            ("G1_FACE_TEST_ASSETS", "G1_FACE_TEST_PORTRAITS")),
                    reason="requires local test models and the separate portrait folders")
def test_rector_on_unseen_photos_and_with_guest(tmp_path):
    assets = Path(os.environ["G1_FACE_TEST_ASSETS"])
    portraits = Path(os.environ["G1_FACE_TEST_PORTRAITS"])
    training = tmp_path / "training"
    training.mkdir()
    held_out, other = [], []
    for folder in sorted(p for p in portraits.iterdir() if p.is_dir()):
        if folder.name.strip() != RECTOR_LABEL:
            (training / folder.name).symlink_to(folder.resolve(), target_is_directory=True)
            other.extend(sorted(folder.glob("*.jpg")))
            continue
        refs = training / folder.name
        refs.mkdir()
        for photo in sorted(folder.iterdir(), key=lambda p: int(p.stem)):
            if int(photo.stem) in range(1, 8):
                (refs / photo.name).symlink_to(photo.resolve())
            else:
                held_out.append(photo)
    assert [p.stem for p in held_out] == ["8", "9", "10"]
    names, rows = from_photos(training, assets)
    assert list(names).count(RECTOR_LABEL) == 7
    gallery = tmp_path / "training.npz"
    save_new(gallery, names, rows)

    rclpy.init(args=[])
    options = [Parameter("models_dir", value=str(assets)),
               Parameter("faces_db_path", value=str(gallery))]
    try:
        test = Bench(FaceRecNode(parameter_overrides=options))
        try:
            for photo in held_out:
                # Require a fresh match on each photo, without tracking hysteresis.
                test.node.engine.reset()
                face, = test.send_image(cv2.imread(str(photo)))
                assert face.is_known and face.identity == RECTOR_LABEL, photo.name
            guest = cv2.imread(str(assets / "astronaut.png"))
            stranger, = test.send_image(guest)
            assert not stranger.is_known
            known, = test.send_image(cv2.imread(str(other[0])))
            assert known.is_known and known.identity != RECTOR_LABEL
            assert not test.send_image(np.zeros_like(guest))
            test.node.engine.reset()
            portrait = cv2.imread(str(held_out[0]))
            side = portrait.shape[0]
            pair = np.hstack([cv2.resize(guest, (side, side)), portrait])
            faces = test.send_image(pair)
            assert len(faces) == 2 and sum(f.is_known for f in faces) == 1
            assert [flag.data for flag in test.flags] == [
                True, True, True, False, False, False, True]
            assert not test.errors
        finally:
            test.close()
    finally:
        rclpy.try_shutdown()
