#!/usr/bin/env bash
# Демонстрация в отдельном локальном домене ROS.
cd "$(dirname "$0")" || exit 1
source env.sh || exit 1
export ROS_DOMAIN_ID=125 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
bin=install/main_logic/lib/main_logic
if [[ ! -x "$bin/main_logic" ]]; then
    echo "Сначала выполни source env.sh && colcon build" >&2
    exit 1
fi
pids=()

# Вход: нет.
# Выход: код завершения (int).
# При выходе из пульта завершает только запущенные здесь ноды.
cleanup() {
    kill "${pids[@]}" 2>/dev/null || true
    wait
}
trap cleanup EXIT
for node in mock_cv mock_arm mock_loco main_logic; do
    "$bin/$node" &
    pids+=("$!")
done
"$bin/mock_duplex"
