"""Start only the front USB camera."""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue

from g1_camera_drivers.capture import WEBCAM


def generate_launch_description():
    defaults = {"device": WEBCAM, "width": 2592, "height": 1944, "fps": 30,
                "frame_id": "webcam_color_optical_frame"}
    return LaunchDescription([
        *[DeclareLaunchArgument(key, default_value=str(value)) for key, value in defaults.items()],
        Node(package="g1_camera_drivers", executable="webcam", output="screen",
             parameters=[{key: ParameterValue(LaunchConfiguration(key), value_type=type(value))
                          for key, value in defaults.items()}]),
    ])
