"""Package metadata and console script (works with older pip/setuptools)."""
from pathlib import Path

from setuptools import setup, find_packages

README = (Path(__file__).parent / "README.md").read_text(encoding="utf-8")

setup(
    name="cuesafe",
    version="1.0.0",
    description="Find duplicate audio files by SHA-256 and Chromaprint fingerprints.",
    long_description=README,
    long_description_content_type="text/markdown",
    license="GPL-3.0-or-later",
    classifiers=[
        "License :: OSI Approved :: GNU General Public License v3 or later (GPLv3+)",
    ],
    python_requires=">=3.9",
    packages=find_packages(include=["music_dedupe*"]),
    install_requires=[
        "mutagen>=1.47.0",
        "pyacoustid>=1.2.2",
        "tqdm>=4.66.0",
    ],
    extras_require={
        "dev": ["pytest>=7.0.0"],
    },
    entry_points={
        "console_scripts": [
            "cuesafe = music_dedupe.__main__:main",
        ],
    },
)
