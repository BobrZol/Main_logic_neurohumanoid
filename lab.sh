#!/usr/bin/env bash
# Лабораторный запуск через Python API ROS 2 для систем без команды ros2 launch.
set -e
cd "$(dirname "$0")"
source env.sh
[[ -x install/main_logic/lib/main_logic/observer ]] || { echo "Сначала выполни ./deploy.sh"; exit 1; }
export PYTHONUNBUFFERED=1
unset CYCLONEDDS_URI
export G1_LOG_TRANSCRIPTS="${G1_LOG_TRANSCRIPTS:-1}"
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp ROS_DOMAIN_ID=127 ROS_LOCALHOST_ONLY=1
export ROS_LOG_DIR="$PWD/log/lab" ROS_HOME="$PWD/log/ros"
case "$*" in
    observer) exec install/main_logic/lib/main_logic/observer ;;
    --check|--real|"--voice --real"|"--real --voice") ;;
    *) echo "Для физических движений G1 укажи ./lab.sh --real [--voice]. Проверка без запуска — ./lab.sh --check" >&2; exit 2 ;;
esac
if [[ "$*" != --check ]]; then
    mkdir -p local
    exec 9>local/lab.lock
    flock -n 9 || { echo "Уже запущен lab.sh. Проверь jobs -l."; exit 1; }
fi
if [[ "$*" == --real ]]; then
    bash checks/robot.sh --no-voice
else
    bash checks/robot.sh
fi
exec python3 -c '
import os
from pathlib import Path
import runpy
import sys
from launch import LaunchService
from launch.actions import SetLaunchConfiguration
from launch import LaunchDescription

def description(name, file):
    """
    Вход: name (str) — пакет, file (str) — файл запуска.
    Выход: LaunchDescription — описание нод.
    Загружает описание без запуска оборудования.
    """
    path = f"install/{name}/share/{name}/launch/{file}.launch.py"
    return runpy.run_path(path)["generate_launch_description"]()

lab = description("main_logic", "lab")
if "--check" in sys.argv:
    description("g1_camera_drivers", "webcam")
    description("g1_face_rec", "face_rec")
    description("g1_voice_dialog", "voice_dialog")
    print("Описания запуска загружены")
    sys.exit(0)
if "--real" not in sys.argv:
    sys.exit("Нужен явный флаг --real")
print("G1: физическое управление рукой и ногами. Пояс отключён.", flush=True)
settings = [SetLaunchConfiguration("real", "true")]
device = os.getenv("G1_CAMERA") or next(Path("/dev/v4l/by-id").glob("usb-Wed_Camera_*-video-index0"))
print("Камера 1280x720 @ 30 fps", device, flush=True)
settings.extend([SetLaunchConfiguration("device", str(device)),
                 SetLaunchConfiguration("width", "1280"),
                 SetLaunchConfiguration("height", "720")])
if "--voice" in sys.argv:
    settings.append(SetLaunchConfiguration("voice", "true"))
lab = LaunchDescription([*settings, lab])
service = LaunchService()
service.include_launch_description(lab)
sys.exit(service.run())
' "$@"
