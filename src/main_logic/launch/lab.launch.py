"""Лабораторный прогон с камерой, голосом по запросу и реальными приводами."""
import os
from pathlib import Path

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare


def generate_launch_description() -> LaunchDescription:
    """
    Вход: нет.
    Выход: LaunchDescription — состав лабораторного стенда.
    Включает управление ногами и рукой после явного выбора real=true.
    """
    models = Path.home() / '.local/share/g1-face-rec/models'
    return LaunchDescription([
        DeclareLaunchArgument('real', choices=['true'], description='Физические движения G1'),
        DeclareLaunchArgument('voice', default_value='false', description='Микрофон и Live API'),
        DeclareLaunchArgument('camera', default_value='true', description='Запустить фронтальную камеру'),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource([FindPackageShare('g1_camera_drivers'), '/launch/webcam.launch.py']),
            condition=IfCondition(LaunchConfiguration('camera'))),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource([FindPackageShare('g1_face_rec'), '/launch/face_rec.launch.py']),
            launch_arguments={
                'models_dir': os.getenv('G1_MODELS', str(models)),
                'faces_db_path': os.getenv('G1_FACES_DB', ''),
            }.items()),
        Node(package='loco_tracker', executable='loco_tracker', output='screen',
             parameters=[{'shadow': False, 'use_waist': False, 'legs_enabled': True}],
             remappings=[('loco/target', 'cv/rector_pos')]),
        Node(package='handshake_node', executable='arm_control', output='screen',
             parameters=[{'dry_run': False, 'standalone': False}]),
        Node(package='main_logic', executable='main_logic', output='screen'),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource([FindPackageShare('g1_voice_dialog'), '/launch/voice_dialog.launch.py']),
            condition=IfCondition(LaunchConfiguration('voice'))),
    ])
