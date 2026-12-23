# Подключить из Bash через source env.sh до запуска нод.
workspace_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || return 1
if [[ -z "${ROS_DISTRO:-}" ]]; then
    for setup in "$workspace_root/.ros_setup.bash" /opt/ros/humble/setup.bash /opt/ros/jazzy/setup.bash; do
        if [[ -f "$setup" ]]; then
            source "$setup" || return 1
            break
        fi
    done
    unset setup
fi
if ! command -v ros2 >/dev/null; then
    echo 'Сначала подключи окружение ROS 2 Humble или Jazzy.' >&2
    return 1
fi
if [[ -f "$workspace_root/install/local_setup.bash" && "${G1_BUILD_ONLY:-0}" != 1 ]]; then
    source "$workspace_root/install/local_setup.bash" || return 1
fi
if [[ -z "${ROS_DISTRO:-}" && "$(command -v ros2)" == /opt/ros/humble/bin/ros2 ]]; then
    export ROS_DISTRO=humble
fi
export PYTHONPATH="$workspace_root/external/face_rec${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONPATH="$workspace_root/local/voice:$workspace_root/local/speech:$PYTHONPATH"
if [[ -d "$workspace_root/models" ]]; then
    export G1_MODELS="${G1_MODELS:-$workspace_root/models}"
fi
if [[ -x "$workspace_root/local/arm-python" ]]; then
    export HANDSHAKE_PYTHON="${HANDSHAKE_PYTHON:-$workspace_root/local/arm-python}"
fi
if [[ -z "${G1_FACES_DB:-}" && -s "$HOME/face_rec_assets/faces_db_ros2.npz" ]]; then
    export G1_FACES_DB="$HOME/face_rec_assets/faces_db_ros2.npz"
fi
unset workspace_root
