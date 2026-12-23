"""Выбор лица и преобразование направления камеры в цель LocoTracker."""

from math import cos, isfinite, pi, sin

from g1_face_rec_interfaces.msg import Face, FaceArray
from geometry_msgs.msg import PointStamped

RECTOR = 'Дмитрий Викторович Ливанов'


def select_face(frame: FaceArray, name: str) -> Face | None:
    """
    Вход: frame (FaceArray) — лица в кадре, name (str) — метка или часть ФИО.
    Выход: Face | None — единственное подходящее лицо.
    По умолчанию предпочитает ректора, при неоднозначности не угадывает цель.
    """
    label = name.strip().casefold()
    if label == 'ректор':
        label = RECTOR.casefold()
    matches = []
    for face in frame.faces:
        identity = face.identity.casefold()
        if not face.is_known:
            continue
        if label and (identity == label or label in identity.split()):
            matches.append(face)
        elif not label and identity == RECTOR.casefold():
            matches.append(face)
    if not label and not matches and len(frame.faces) == 1:
        return frame.faces[0]
    return matches[0] if len(matches) == 1 else None


def direction(frame: FaceArray, name: str, now_ns: int, offset: float) -> PointStamped | None:
    """
    Вход: frame (FaceArray), name (str), now_ns (int) — время ROS, offset (float) — поправка в радианах.
    Выход: PointStamped | None — точка на луче или отсутствие свежей цели.
    Для неподвижной талии переносит азимут камеры на условный радиус 2 м.
    """
    stamp = frame.header.stamp
    captured = stamp.sec * 10**9 + stamp.nanosec
    if captured <= 0 or not 0 <= now_ns - captured <= 300_000_000:
        return None
    face = select_face(frame, name)
    if face is None or not isfinite(face.azimuth_rad) or abs(face.azimuth_rad) > pi / 2:
        return None
    angle = face.azimuth_rad + offset
    target = PointStamped()
    target.header.stamp = stamp
    target.header.frame_id = 'base_link'
    target.point.x = 2.0 * cos(angle)
    target.point.y = 2.0 * sin(angle)
    return target
