#!/usr/bin/env bash
# Запускается deploy.sh из корня после подключения ROS.
set -eo pipefail
mkdir -p local models
touch local/COLCON_IGNORE
export PIP_CACHE_DIR="$PWD/local/pip"
# Вход: имя файла, путь в OpenCV Zoo, SHA256 (строки).
# Выход: код проверки. Сохраняет только проверенные файлы в models.
prepare_model() (
    set -e
    file="models/$1"
    if [[ ! -e "$file" ]]; then
        tmp=$(mktemp models/.download.XXXXXX)
        trap 'rm -f "$tmp"' EXIT
        if [[ -s "$HOME/face_rec_assets/models/$1" ]]; then
            cp "$HOME/face_rec_assets/models/$1" "$tmp"
        else
            curl -fSL --retry 3 --connect-timeout 15 --max-time 300 \
                "https://media.githubusercontent.com/media/opencv/opencv_zoo/$2/$1" -o "$tmp"
        fi
        echo "$3  $tmp" | sha256sum -c -
        mv -n "$tmp" "$file"
    fi
    echo "$3  $file" | sha256sum -c -
)
if [[ -z "$G1_MODELS" || "$G1_MODELS" == "$PWD/models" ]]; then
    prepare_model face_detection_yunet_2022mar.onnx a85f1ea9ecf1c6293d37bd2679e8d01eb32f04fb/models/face_detection_yunet \
        50ef07f702a31741ca46a4c0d947773b64143b9362780237bf0d427d6c79bab7
    prepare_model face_recognition_sface_2021dec.onnx main/models/face_recognition_sface \
        0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79
fi
if ! python3 -c 'import vosk' 2>/dev/null; then
    python3 -m pip install --target local/speech vosk==0.3.45 websockets==12.0
fi
if [[ -z "$HANDSHAKE_PYTHON" ]]; then
    # Изолируем зависимости руки от ROS, OpenCV и системного NumPy.
    python3 -m pip install --target local/arm --no-deps \
        torch==2.2.2 gymnasium==0.29.1 mujoco==3.3.7 sympy==1.12.1 \
        absl-py cloudpickle etils farama-notifications filelock fsspec glfw \
        importlib-resources jinja2 markupsafe mpmath networkx PyOpenGL typing-extensions zipp
    cat >local/arm-python <<'PY'
#!/usr/bin/env bash
export PYTHONPATH="$(dirname "$0")/arm:$PYTHONPATH:$(/usr/bin/python3 -m site --user-site)"
exec /usr/bin/python3 "$@"
PY
    chmod +x local/arm-python
fi
