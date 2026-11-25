from setuptools import find_packages, setup

setup(
    name="prj287",
    version="0.1.0",
    packages=find_packages(where="src"),
    package_dir={"": "src"},
)
