#!/usr/bin/env bash
# Сборка и проверка локальной копии. Не запускает драйверы робота.
set -eo pipefail
cd "$(dirname "$0")"
deps=false
robot=false
prepare=false
for option in "$@"; do
    case "$option" in
        --prepare-robot) prepare=true; robot=true ;;
        --deps) deps=true ;;
        --check-robot) robot=true ;;
        -h|--help) echo 'deploy.sh [--deps] [--check-robot] [--prepare-robot] — сборка и локальные тесты. --deps устанавливает зависимости через rosdep.'; exit 0 ;;
        *) echo "Неизвестная опция $option" >&2; exit 2 ;;
    esac
done

mkdir -p local
touch local/COLCON_IGNORE
exec 9>local/lab.lock
flock -n 9 || { echo "Идёт сборка или лабораторный запуск. Дождись завершения."; exit 1; }
G1_BUILD_ONLY=1 source ./env.sh
for tool in git colcon python3; do
    command -v "$tool" >/dev/null || { echo "Не найден $tool" >&2; exit 1; }
done
echo "ROS 2 $ROS_DISTRO, $(python3 -V), $(uname -m)"
# Не переключать чужие локальные ветки и не затирать правки в подмодулях.
if git submodule status | grep -E '^[+U]'; then
    echo 'Сначала проверь изменённые ревизии подмодулей.' >&2
    exit 1
fi
GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null git submodule update --init --recursive --jobs 3
for package in src/*; do
    [[ -f "$package/package.xml" ]] || { echo "Нет $package/package.xml" >&2; exit 1; }
done
if $deps; then
    command -v rosdep >/dev/null || { echo 'Нужен настроенный rosdep.' >&2; exit 1; }
    rosdep update --rosdistro "$ROS_DISTRO"
    rosdep install --from-paths src/* --ignore-src --skip-keys=ament_python --rosdistro "$ROS_DISTRO" -y
fi

if $prepare; then
    [[ "$ROS_DISTRO" == humble && "$(uname -m)" == aarch64 && "$(python3 -c 'import sys;print(sys.executable)')" == /usr/bin/python3 ]] || {
        echo 'Для подготовки G1 нужен системный /usr/bin/python3, Humble, aarch64. Выйди из venv.' >&2
        exit 1
    }
    bash checks/prepare.sh
    G1_BUILD_ONLY=1 source ./env.sh
fi
if ! python3 -c "from websocket import create_connection" 2>/dev/null; then
    python3 -m pip install --target local/voice --no-deps websocket-client==1.8.0
fi
python3 -c 'import rclpy, numpy, PIL, pytest; from websocket import create_connection' || {
    echo 'Проверь Python и зависимости ROS. Для системной установки есть ./deploy.sh --deps' >&2
    exit 1
}
colcon build --base-paths src --parallel-workers "${BUILD_WORKERS:-2}"
source install/local_setup.bash
python3 -c 'import runpy; runpy.run_path("install/main_logic/share/main_logic/launch/lab.launch.py")["generate_launch_description"]()'
LIGHT_DEMO=1 python3 -m pytest -q test_scenario.py
echo 'Сборка и тесты пройдены. Для работы в терминале выполни source env.sh'
if $robot; then
    ./lab.sh --check
fi
