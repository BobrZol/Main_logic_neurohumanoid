#!/usr/bin/env bash
# Сборка и проверка локальной копии. Не запускает драйверы робота.
set -eo pipefail
cd "$(dirname "$0")"
deps=false
robot=false
for option in "$@"; do
    case "$option" in
        --deps) deps=true ;;
        --check-robot) robot=true ;;
        -h|--help) echo 'deploy.sh [--deps] [--check-robot] — сборка и локальные тесты. --deps устанавливает зависимости через rosdep.'; exit 0 ;;
        *) echo "Неизвестная опция $option" >&2; exit 2 ;;
    esac
done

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
git submodule update --init --recursive --jobs 3
for package in src/*; do
    [[ -f "$package/package.xml" ]] || { echo "Нет $package/package.xml" >&2; exit 1; }
done
if $deps; then
    command -v rosdep >/dev/null || { echo 'Нужен настроенный rosdep.' >&2; exit 1; }
    rosdep update --rosdistro "$ROS_DISTRO"
    rosdep install --from-paths src/* --ignore-src --rosdistro "$ROS_DISTRO" -y
fi

python3 -c 'import rclpy, numpy, PIL, websocket, pytest' || {
    echo 'Проверь Python и зависимости ROS. Для системной установки есть ./deploy.sh --deps' >&2
    exit 1
}
colcon build --base-paths src --parallel-workers "${BUILD_WORKERS:-2}"
source install/local_setup.bash
ros2 launch main_logic lab.launch.py --show-args >/dev/null
LIGHT_DEMO=1 python3 -m pytest -q test_scenario.py
echo 'Сборка и тесты пройдены. Для работы в терминале выполни source env.sh'
if $robot; then
    bash checks/robot.sh
fi
