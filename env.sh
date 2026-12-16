# Подключить из Bash через source env.sh до сборки или запуска нод.
workspace_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || return 1
if [[ -f "$workspace_root/.ros_setup.bash" ]]; then
    source "$workspace_root/.ros_setup.bash" || return 1
elif [[ -z "${ROS_DISTRO:-}" && -f /opt/ros/jazzy/setup.bash ]]; then
    source /opt/ros/jazzy/setup.bash || return 1
fi

if ! command -v ros2 >/dev/null; then
    echo 'Сначала подключи окружение ROS 2.' >&2
    return 1
fi
if [[ -f "$workspace_root/install/local_setup.bash" ]]; then
    source "$workspace_root/install/local_setup.bash" || return 1
fi
unset workspace_root
