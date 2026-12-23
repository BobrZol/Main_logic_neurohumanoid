"""Convert the observations of one frame. Do not select or persist a person."""
import cv2
import numpy as np

from g1_face_rec_interfaces.msg import Face, FaceArray

MAX_WIDTH, MAX_HEIGHT = 640, 480


def decode_bgr(message):
    if not message.data or len(message.data) > 16 * 1024 * 1024:
        raise ValueError("invalid compressed frame size")
    encoded = np.frombuffer(message.data, dtype=np.uint8)
    frame = cv2.imdecode(encoded, cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if frame is None:
        raise ValueError("cannot decode image")
    return frame


def recognition_frame(frame):
    """Fit the entire view into the demo's working size without enlarging it."""
    height, width = frame.shape[:2]
    ratio = min(MAX_WIDTH / width, MAX_HEIGHT / height)
    if ratio >= 1:
        return frame
    size = max(1, round(width * ratio)), max(1, round(height * ratio))
    return cv2.resize(frame, size, interpolation=cv2.INTER_AREA)


def to_face(obs, scale_x, scale_y):
    """Map all pixel coordinates back to the source JPEG. Angles are in radians."""
    x, y, w, h = obs.bbox
    cx, cy = obs.face_center
    return Face(
        track_id=int(obs.track_id),
        identity=obs.identity,
        is_known=bool(obs.is_known),
        guest_id=int(obs.guest_id or 0),
        confidence=float(obs.confidence),
        similarity=float(obs.similarity),
        is_frontal=bool(obs.is_frontal),
        bbox=[x * scale_x, y * scale_y, w * scale_x, h * scale_y],
        face_center=[cx * scale_x, cy * scale_y],
        landmarks=(obs.landmarks * (scale_x, scale_y)).ravel().tolist(),
        azimuth_rad=float(obs.azimuth_rad),
        elevation_rad=float(obs.elevation_rad),
        raw_azimuth_rad=float(obs.raw_azimuth_rad),
        raw_elevation_rad=float(obs.raw_elevation_rad),
    )


def observations(engine, message, stamp_ns):
    source = decode_bgr(message)
    height, width = source.shape[:2]
    frame = recognition_frame(source)
    scale_x, scale_y = width / frame.shape[1], height / frame.shape[0]
    fx, fy, cx, cy = engine.config.camera.intrinsics(width, height)
    intrinsics = (fx / scale_x, fy / scale_y, cx / scale_x, cy / scale_y)
    result = engine.process(frame, timestamp=stamp_ns / 1e9, intrinsics=intrinsics)
    return FaceArray(header=message.header, width=width, height=height,
                     faces=[to_face(face, scale_x, scale_y) for face in result.faces])
