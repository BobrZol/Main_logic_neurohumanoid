from io import BytesIO
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from g1_camera_drivers.capture import Capture, WEBCAM, ffmpeg_command, read_jpeg


def part(jpeg):
    return f"--ffmpeg\r\nContent-type: image/jpeg\r\nContent-length: {len(jpeg)}\r\n\r\n".encode() + jpeg + b"\r\n"


def test_driver_copies_jpeg_without_reencoding_or_opening_audio():
    args = ffmpeg_command(WEBCAM, 2592, 1944, 30)
    assert args[args.index("-i") + 1] == WEBCAM
    assert args[args.index("-c:v") + 1] == "copy"
    assert "-an" in args and "video4linux2" in args
    assert args[-3:] == ["-f", "mpjpeg", "pipe:1"]


def test_multipart_handles_embedded_thumbnail_and_two_frames():
    jpeg = b"\xff\xd8inner thumbnail\xff\xd9next\xff\xd9"
    stream = BytesIO(part(jpeg) * 2)
    assert read_jpeg(stream) == read_jpeg(stream) == jpeg
    with pytest.raises(EOFError):
        read_jpeg(stream)


@pytest.mark.parametrize("data", [
    b"invalid\r\n", b"--ffmpeg\r\nContent-Length: 16777217\r\n\r\n",
    part(b"wrong format"), part(b"\xff\xd8truncated\xff\xd9")[:-7],
    part(b"\xff\xd8missing end"),
])
def test_bad_stream(data):
    with pytest.raises(ValueError):
        read_jpeg(BytesIO(data))


@pytest.mark.parametrize("bad_index", [0, 3, 5])
def test_corrupt_part_does_not_end_warmup_or_capture(bad_index):
    frames = [b"\xff\xd8" + bytes([i]) + b"\xff\xd9" for i in range(7)]
    frames[bad_index] = b"\xff\xd8no end"
    published = []

    def consume():
        if capture.error is None:
            published.append(capture.take())

    capture = Capture(iter(range(10)).__next__, consume)
    capture.process = SimpleNamespace(stdout=BytesIO(b"".join(map(part, frames))))
    capture._read()
    assert isinstance(capture.error, EOFError)  # Only the actual end of the pipe is fatal.
    assert capture.dropped == 1
    assert published == list(enumerate(f for i, f in enumerate(frames) if i >= 4 and i != bad_index))


@pytest.mark.parametrize("broken", [
    b"bad boundary\r\n", b"--ffmpeg\r\nContent-Length: ?\r\n\r\n",
    b"--ffmpeg\r\nContent-Length: 400\r\n\r\nshort",
])
def test_stream_damage_still_reaches_the_node(broken):
    capture = Capture(None, lambda: None)
    capture.process = SimpleNamespace(stdout=BytesIO(broken))
    capture._read()
    with pytest.raises(ValueError):
        capture.take()


def test_device_missing(tmp_path):
    with patch("subprocess.Popen") as popen, pytest.raises(OSError):
        Capture(None, None).start(str(tmp_path / "missing"), 640, 480, 30)
    popen.assert_not_called()


@pytest.mark.parametrize("rc, message", [(0, b""), (1, b"cannot stat"), (2, b"")])
def test_skip_on_busy_device_or_probe_failure(rc, message):
    colour = Path(WEBCAM)
    metadata = colour.with_name(colour.name.replace("index0", "index1"))
    result = subprocess.CompletedProcess("fuser", rc, stdout=b"", stderr=message)
    stream = Capture(None, None)
    with patch.object(Path, "is_char_device", return_value=True), \
            patch.object(Path, "resolve", return_value=Path("/dev/video8")), \
            patch.object(Path, "glob", return_value=[colour, metadata]), \
            patch("subprocess.run", return_value=result) as probe, \
            patch("subprocess.Popen") as popen, pytest.raises(OSError):
        stream.start(WEBCAM, 640, 480, 30)
    assert probe.call_args.args[0] == ["fuser", str(colour), str(metadata)]
    popen.assert_not_called()
    stream.close()


def test_take_latest_once_and_stop_on_stream_failure():
    capture = Capture(None, None)
    capture.latest = (1, b"ok")
    assert capture.take() == (1, b"ok")
    assert capture.take() is None
    capture.latest = (2, b"old")
    capture.error = EOFError()
    with pytest.raises(EOFError):
        capture.take()
