#!/usr/bin/env bash
# Проверяет локальные зависимости, не открывает устройства и сетевые сеансы.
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
check_requirement 'Cyclone DDS для ROS' ros2 pkg prefix rmw_cyclonedds_cpp
check_requirement 'SDK Unitree для голоса и поворотов' python3 -c 'from unitree_sdk2py.g1.audio.g1_audio_client import AudioClient; import unitree_sdk2py.core.channel'
check_requirement 'Python для рукопожатия (HANDSHAKE_PYTHON)' "${HANDSHAKE_PYTHON:-python3}" -s -c 'import rclpy, torch, gymnasium, mujoco, cyclonedds, numpy; from g1_interfaces.action import ExecuteMotion'
check_requirement 'Настройки Live и прокси (G1_DIALOG_ENV)' python3 -c 'from g1_voice_dialog.transport import load_settings; load_settings()'
check_requirement 'Vosk и русская модель (G1_VOSK_MODEL)' python3 -c 'import os, vosk; from pathlib import Path; from g1_voice_dialog.voice import VOSK_MODEL; assert (Path(os.getenv("G1_VOSK_MODEL", VOSK_MODEL)).expanduser() / "am/final.mdl").is_file()'
for tool in arecord amixer ffmpeg; do check_requirement "$tool" command -v "$tool"; done
check_requirement 'OpenCV, YuNet и SFace и загрузка базы (G1_MODELS)' python3 -c 'import os; from pathlib import Path; from g1_face_rec.face_rec_node import MODELS, FaceRecConfig, FaceEngine; FaceEngine(FaceRecConfig.create(models_dir=Path(os.getenv("G1_MODELS", MODELS)).expanduser(), faces_db_path=os.getenv("G1_FACES_DB") or None, auto_download=False))'
check_requirement 'База лиц ректора (G1_FACES_DB)' test -s "${G1_FACES_DB:-}"
echo "Не прошли проверку — $missing. Устройства и движение не проверялись."
exit "$((missing != 0))"
