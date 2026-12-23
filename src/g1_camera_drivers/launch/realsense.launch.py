"""Start the stock D435i driver once. It owns RGB, aligned depth, CameraInfo and TF."""
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration

from g1_camera_drivers.capture import REALSENSE_COLOR, require_free


def start_camera(context):
    # The ROS driver uses librealsense. The device path is only for the occupancy check.
    require_free(LaunchConfiguration("color_device").perform(context))
    get_package_share_directory("compressed_image_transport")
    package = Path(get_package_share_directory("realsense2_camera"))
    arguments = {
        "camera_namespace": "camera",
        "camera_name": "camera",
        "enable_color": "true",
        "enable_depth": "true",
        "enable_sync": "true",
        "align_depth.enable": "true",
        "publish_tf": "true",
        "rgb_camera.color_profile": LaunchConfiguration("color_profile").perform(context),
        "depth_module.depth_profile": LaunchConfiguration("depth_profile").perform(context),
        "serial_no": LaunchConfiguration("serial_no").perform(context),
    }
    return [IncludeLaunchDescription(
        PythonLaunchDescriptionSource(str(package / "launch" / "rs_launch.py")),
        launch_arguments=arguments.items(),
    )]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("color_device", default_value=REALSENSE_COLOR),
        DeclareLaunchArgument("serial_no", default_value="''"),
        DeclareLaunchArgument("color_profile", default_value="640x480x15"),
        DeclareLaunchArgument("depth_profile", default_value="640x480x15"),
        OpaqueFunction(function=start_camera),
    ])
