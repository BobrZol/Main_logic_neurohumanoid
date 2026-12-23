"""V4L2 capture from the front WebCamera. The camera supplies the JPEG bytes."""
import logging
import subprocess
from itertools import count
from pathlib import Path
from threading import Event, Lock, Thread

USB = "/dev/v4l/by-path/platform-3610000.xhci-usb-0:"
WEBCAM = USB + "2.3.1:1.0-video-index0"
REALSENSE_COLOR = USB + "3:1.3-video-index0"


class DamagedJPEG(ValueError):
    """The entire multipart payload was consumed and the next part can be read."""


def require_free(device):
    """Check all the video interfaces on the same USB device before opening it."""
    path = Path(device)
    if not path.is_char_device() or not path.resolve().name.startswith("video"):
        raise OSError(f"Нет видеоустройства {device}")
    paths = [path]
    if path.parent == Path("/dev/v4l/by-path"):
        paths = sorted(path.parent.glob(path.name.rsplit(":", 1)[0] + ":*"))
    if not paths:
        raise OSError(f"Устройство отключено: {device}")
    check = subprocess.run(["fuser", *map(str, paths)], capture_output=True, timeout=3)
    if check.returncode == 0:
        raise OSError(f"Камера занята. Используйте уже работающий поток: {device}")
    if check.returncode != 1 or check.stderr.strip():
        raise OSError(f"Не удалось проверить занятость: {device}")


def ffmpeg_command(device, width, height, fps):
    return [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-f", "video4linux2", "-input_format", "mjpeg",
        "-video_size", f"{width}x{height}", "-framerate", str(fps), "-i", device,
        "-an", "-c:v", "copy", "-flush_packets", "1", "-f", "mpjpeg", "pipe:1",
    ]


def read_jpeg(pipe):
    # Multipart lengths also handle JPEGs containing a second thumbnail.
    boundary = pipe.readline(128)
    if boundary == b"\r\n":
        boundary = pipe.readline(128)
    if not boundary:
        raise EOFError("WebCamera закрыла видеопоток")
    if boundary.strip() != b"--ffmpeg":
        raise ValueError("Неверная граница кадра MJPEG")
    size = 0
    for _ in range(8):
        line = pipe.readline(256)
        if line == b"\r\n":
            break
        name, _, value = line.partition(b":")
        if name.lower() == b"content-length":
            size = int(value)
    else:
        raise ValueError("Повреждён заголовок MJPEG")
    if not 0 < size <= 16 * 1024 * 1024:
        raise ValueError("Недопустимый размер JPEG")
    data = pipe.read(size)
    if len(data) != size:
        raise ValueError(f"Обрыв потока MJPEG. Получено {len(data)} из {size} байт")
    if not data.startswith(b"\xff\xd8") or b"\xff\xd9" not in data:
        raise DamagedJPEG("Повреждён JPEG")
    return data


class Capture:
    """Drain FFmpeg independently of ROS. A slow publisher cannot build a queue."""

    def __init__(self, clock, notify):
        self.clock = clock
        self.notify = notify
        self.thread = None
        self.process = None
        self.stopping = Event()
        self.lock = Lock()
        self.latest = None
        self.error = None
        self.dropped = 0

    def start(self, device, width, height, fps):
        require_free(device)
        self.process = subprocess.Popen(
            ffmpeg_command(device, width, height, fps),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        )
        self.thread = Thread(target=self._read, name="webcam-mjpeg")
        self.thread.start()

    def _read(self):
        try:
            with self.process.stdout as pipe:
                for index in count():
                    try:
                        data = read_jpeg(pipe)
                    except DamagedJPEG:
                        self.dropped += 1
                        if self.dropped == 1:
                            logging.getLogger(__name__).warning("WebCamera пропустила повреждённый JPEG")
                        continue
                    if index < 4:  # Exposure warm-up, including any discarded frames.
                        continue
                    # Let FFmpeg finish its last write before we close the pipe.
                    if self.stopping.is_set():
                        continue
                    stamp = self.clock()
                    with self.lock:
                        self.latest = (stamp, data)
                    self.notify()
        except (OSError, EOFError, ValueError) as exc:
            if not self.stopping.is_set():
                with self.lock:
                    self.error = exc
                self.notify()

    def take(self):
        with self.lock:
            if self.error is not None:
                raise self.error
            frame, self.latest = self.latest, None
            return frame

    def close(self):
        self.stopping.set()
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.thread is not None:
            self.thread.join()
