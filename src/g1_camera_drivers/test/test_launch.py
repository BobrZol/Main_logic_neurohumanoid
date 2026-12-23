"""Check the real launch description with mocked device discovery only."""
from pathlib import Path
from runpy import run_path
from unittest.mock import patch

import pytest
from launch import LaunchContext

from g1_camera_drivers.capture import REALSENSE_COLOR


def launcher():
    src = Path(__file__).resolve().parents[1] / "launch/realsense.launch.py"
    return run_path(str(src))["generate_launch_description"]()


def test_d435i_driver_and_palm_contract():
    context = LaunchContext()
    with patch("g1_camera_drivers.capture.require_free") as check, \
            patch("ament_index_python.packages.get_package_share_directory", return_value="/test") as find:
        *declarations, start = launcher().entities
        for declaration in declarations:
            declaration.execute(context)
        include, = start.execute(context)
    check.assert_called_once_with(REALSENSE_COLOR)
    assert [call.args[0] for call in find.call_args_list] == ["compressed_image_transport", "realsense2_camera"]
    args = dict(include.launch_arguments)
    assert args["camera_namespace"] == args["camera_name"] == "camera"
    assert args["rgb_camera.color_profile"] == args["depth_module.depth_profile"] == "640x480x15"
    for flag in ("enable_sync", "enable_depth", "enable_color", "align_depth.enable", "publish_tf"):
        assert args[flag] == "true"


def test_d435i_already_owned():
    context = LaunchContext()
    with patch("g1_camera_drivers.capture.require_free", side_effect=OSError("busy")), \
            patch("ament_index_python.packages.get_package_share_directory") as find:
        *declarations, start = launcher().entities
        for declaration in declarations:
            declaration.execute(context)
        with pytest.raises(OSError, match="busy"):
            start.execute(context)
        find.assert_not_called()
