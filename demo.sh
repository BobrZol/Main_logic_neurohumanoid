#!/usr/bin/env bash
# Локальная демонстрация. Никаких соединений с приводами, камерой и голосовым API.
set -e
cd "$(dirname "$0")"
source env.sh
export ROS_DOMAIN_ID="${DEMO_DOMAIN:-125}" ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
if [[ "$ROS_DISTRO" == humble ]]; then
    unset CYCLONEDDS_URI
    export ROS_LOCALHOST_ONLY=1 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
fi
bin=install/main_logic/lib/main_logic
fake="$PWD/external/mipt-unitree-tracking/tests/fake_sdk"
[[ -f "$fake/unitree_sdk2py/__init__.py" && -x "$bin/main_logic" ]] || {
    echo "Проверь подмодули и выполни source env.sh && colcon build" >&2
    exit 1
}
pids=()
export FAKE_SDK_DIR="$(mktemp -d)"
# Вход: нет.
# Выход: код завершения оболочки (int).
# Завершает только собственные дочерние процессы.
cleanup() {
    kill "${pids[@]}" 2>/dev/null || true
    wait || true
    echo "Журнал имитации LocoTracker — $FAKE_SDK_DIR"
}
trap cleanup EXIT
PYTHONPATH="$fake:$PYTHONPATH" install/loco_tracker/lib/loco_tracker/loco_tracker \
    --ros-args -p shadow:=true -p use_waist:=false -r loco/target:=cv/rector_pos &
pids+=("$!")
fallback=true
if [[ "${LIGHT_DEMO:-0}" != 1 && ( -d .sim/mujoco || -x "$PWD/local/arm-python" ) ]]; then
    fallback=false
    PYTHONPATH="$PWD/.sim:$PYTHONPATH" HANDSHAKE_PYTHON="${HANDSHAKE_PYTHON:-$(command -v python3)}" \
        install/handshake_node/lib/handshake_node/arm_control --ros-args \
        -p dry_run:=true -p standalone:=false &
    pids+=("$!")
fi
"$bin/mock_arm" --ros-args -p simulate_handshake:="$fallback" &
pids+=("$!")
"$bin/mock_cv" &
pids+=("$!")
"$bin/main_logic" &
pids+=("$!")
if [[ "${1:-}" == --test ]]; then
    python3 checks/dialogue.py
else
    "$bin/mock_duplex"
fi
