import os
from distutils.command.build import build  # type: ignore

from setuptools import find_packages, setup


here = os.path.dirname(__file__)


def _read(name: str) -> str:
    path = os.path.join(here, name)
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class CustomBuild(build):
    def run(self):
        try:
            from django.core import management

            management.call_command("compilemessages", verbosity=1)
        except Exception:
            pass
        build.run(self)


setup(
    name="pretix-noderails",
    version="0.1.0",
    description="NodeRails crypto payment provider plugin for Pretix",
    long_description=_read("README.md"),
    long_description_content_type="text/markdown",
    url="https://github.com/noderails/pretix-noderails",
    author="NodeRails",
    author_email="support@noderails.com",
    license="Apache Software License",
    install_requires=[
        "pretix>=4.16",
        "requests>=2.28",
    ],
    python_requires=">=3.9, <4",
    extras_require={
        "test": [
            "pytest>=7",
            "pytest-django>=4",
            "responses>=0.23",
        ],
        "lint": [
            "flake8>=6",
        ],
    },
    packages=find_packages(exclude=["tests", "tests.*"]),
    include_package_data=True,
    cmdclass={"build": CustomBuild},
    entry_points={
        "pretix.plugin": [
            "pretix_noderails=pretix_noderails:PretixPluginMeta",
        ],
    },
)
