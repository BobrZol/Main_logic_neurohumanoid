from setuptools import setup

name = "g1_face_rec"
setup(
    name=name,
    version="0.1.0",
    packages=[name],
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + name]),
        ("share/" + name, ["package.xml"]),
        ("share/" + name + "/launch", ["launch/face_rec.launch.py"]),
    ],
    install_requires=["setuptools"],
    zip_safe=False,
    maintainer="G1 maintainers",
    maintainer_email="unitree@localhost.localdomain",
    description="ROS 2 wrapper for the face_rec engine.",
    license="Unspecified",
    entry_points={"console_scripts": ["face_rec_node = g1_face_rec.face_rec_node:main"]},
)
