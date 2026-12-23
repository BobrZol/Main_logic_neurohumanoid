#!/usr/bin/env bash
# Проверяет локальные зависимости, без движения. Для голоса проверяет TCP до прокси.
set -eo pipefail
cd "$(dirname "$0")/.."
source env.sh
missing=0
# Вход: описание (str), проверочная команда (str) и её аргументы (str).
# Выход: 0 (int). Учитывает ошибку без прерывания остальных проверок.
check_requirement() {
    local description="$1"
    shift
    if "$@" >/dev/null 2>&1; then
        echo "[OK] $description"
    else
        echo "[НЕТ] $description"
        missing=$((missing + 1))
    fi
}
check_requirement 'Сетевой интерфейс eth0 для G1' test -d /sys/class/net/eth0
check_requirement 'Fast DDS для ROS' python3 -c 'from ament_index_python.packages import get_package_prefix; get_package_prefix("rmw_fastrtps_cpp")'
check_requirement 'SDK Unitree для голоса и поворотов' python3 -c 'from unitree_sdk2py.g1.audio.g1_audio_client import AudioClient; import unitree_sdk2py.core.channel'
check_requirement 'Python для рукопожатия (HANDSHAKE_PYTHON)' "${HANDSHAKE_PYTHON:-python3}" -s -c 'import rclpy, torch, gymnasium, mujoco, cyclonedds, numpy; from g1_interfaces.action import ExecuteMotion'
if [[ "$1" != --no-voice ]]; then
    check_requirement 'Настройки Live и прокси (G1_DIALOG_ENV)' python3 -c 'from g1_voice_dialog.transport import load_settings; load_settings()'
    check_requirement 'Vosk и русская модель (G1_VOSK_MODEL)' python3 -c 'import os, vosk; from pathlib import Path; from g1_voice_dialog.voice import VOSK_MODEL; assert (Path(os.getenv("G1_VOSK_MODEL", VOSK_MODEL)).expanduser() / "am/final.mdl").is_file()'
    for tool in arecord amixer ffmpeg; do check_requirement "$tool" command -v "$tool"; done
    check_requirement 'TCP до прокси Live (проверь запуск прокси)' python3 -c '
import socket
from urllib.parse import urlsplit
from g1_voice_dialog.transport import load_settings
proxy = urlsplit("//" + load_settings()["G1_PROXY_ADDR"])
socket.create_connection((proxy.hostname, proxy.port), timeout=3).close()'
    check_requirement 'Вход ALSA (Jieli или G1_MIC)' python3 -c '
import os
from pathlib import Path
from g1_voice_dialog.microphone import jieli_card
card = os.getenv("G1_MIC") or jieli_card()
assert card and (":" in card or any(p.read_text().strip() == card and list(p.parent.glob("pcm*c"))
                                     for p in Path("/proc/asound").glob("card*/id")))'
fi
check_requirement 'OpenCV, YuNet и SFace и загрузка базы (G1_MODELS)' python3 -c 'import os; from pathlib import Path; from g1_face_rec.face_rec_node import MODELS, FaceRecConfig, FaceEngine; FaceEngine(FaceRecConfig.create(models_dir=Path(os.getenv("G1_MODELS", MODELS)).expanduser(), faces_db_path=os.getenv("G1_FACES_DB") or None, auto_download=False))'
if [[ -n "$G1_FACES_DB" ]]; then
    check_requirement 'База лиц (G1_FACES_DB)' test -s "$G1_FACES_DB"
else
    echo '[!] Без базы лиц доступно только сопровождение гостя.'
fi
if [[ -n "$G1_CAMERA" ]]; then
    cameras=("$G1_CAMERA")
else
    cameras=(/dev/v4l/by-id/usb-Wed_Camera_*-video-index0)
fi
if (( ${#cameras[@]} != 1 )) || [[ ! -c "${cameras[0]}" || ! -r "${cameras[0]}" || ! -w "${cameras[0]}" ]]; then
    echo '[НЕТ] Подключи одну внешнюю Wed Camera или задай G1_CAMERA. Проверь права.'
    missing=$((missing + 1))
elif ! command -v fuser >/dev/null; then
    echo '[НЕТ] Для проверки занятости камеры нужен fuser (psmisc)'
    missing=$((missing + 1))
elif fuser -v "${cameras[0]}" >&2; then
    echo
    echo '[НЕТ] Камера занята. Проверь jobs -l и владельца процесса.'
    missing=$((missing + 1))
else
    echo "[OK] Камера ${cameras[0]}"
fi
echo "Не прошли проверку — $missing. Потоки и движение не запускались."
exit "$((missing != 0))"
