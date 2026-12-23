"""Only the face_rec subscriber. Cameras and action servers run independently."""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue

from g1_face_rec.face_rec_node import INPUT, MODELS, RECTOR_LABEL


def generate_launch_description():
    parameters = {
        "models_dir": (MODELS, "Папка с моделями YuNet и SFace"),
        "faces_db_path": ("", "База SFace в формате NPZ. Без базы все лица считаются гостями"),
        "rector_label": (RECTOR_LABEL, "Точная метка в базе для флага cv/is_rector"),
        "hfov_deg": (65.0, "Горизонтальный угол обзора камеры в градусах"),
        "max_age_s": (1.0, "Допустимый возраст кадра в секундах до и после распознавания"),
    }
    return LaunchDescription([
        DeclareLaunchArgument("image_topic", default_value="/" + INPUT,
                              description="Цветные JPEG WebCamera в sensor_msgs/CompressedImage"),
        *[DeclareLaunchArgument(key, default_value=str(value), description=description)
          for key, (value, description) in parameters.items()],
        Node(package="g1_face_rec", executable="face_rec_node", output="screen",
             remappings=[(INPUT, LaunchConfiguration("image_topic"))],
             parameters=[{key: ParameterValue(LaunchConfiguration(key), value_type=type(value))
                          for key, (value, _) in parameters.items()}]),
    ])
