from setuptools import setup

name = "g1_camera_drivers"
setup(
    name=name,
    version="0.1.0",
    packages=[name],
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + name]),
        ("share/" + name, ["package.xml"]),
        ("share/" + name + "/launch", ["launch/webcam.launch.py", "launch/realsense.launch.py"]),
    ],
    install_requires=["setuptools"],
    zip_safe=False,
    maintainer="G1 maintainers",
    maintainer_email="unitree@localhost.localdomain",
    description="Shared WebCamera stream and RealSense launch files for G1.",
    license="Unspecified",
    entry_points={"console_scripts": ["webcam = g1_camera_drivers.webcam:main"]},
)
