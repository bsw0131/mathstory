"""Locate the app's private Pretendard font files without installing system fonts."""

import hashlib
import os
from pathlib import Path
import sys
import tempfile
from urllib.request import urlopen


FAMILY = "Pretendard"
FONT_NAMES = ("Pretendard-Regular.otf", "Pretendard-Bold.otf")
FONT_URL = "https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/"
ASSET_PATHS = {
    name: f"packages/pretendard/dist/public/static/{name}" for name in FONT_NAMES
}
ASSET_PATHS["OFL.txt"] = "LICENSE"
ASSET_HASHES = {
    "Pretendard-Regular.otf": "3ffbacde6ab8411f1d2db54bb9b1f0b3ee2a738932033722cf0388c06aed1c93",
    "Pretendard-Bold.otf": "2e91915fab54df71cc9598ebf608b2bdb54c6fe3c066ac61dff0bc44fca71cc7",
    "OFL.txt": "d31ddd9f2bed32fd7e302a205cf2380ba0de6529152d239ef99cfb6f261bfc04",
}


def find_font_directory():
    roots = [os.getenv("SHORTS_RUNTIME"), *os.getenv("PYTHONPATH", "").split(os.pathsep),
             str(Path(__file__).resolve().parent / ".runtime")]
    for root in filter(None, roots):
        directory = Path(root).resolve() / "shorts-fonts"
        if all((directory / name).is_file() for name in (*FONT_NAMES, "OFL.txt")):
            return directory
    return None


def install_fonts(runtime):
    directory = Path(runtime).resolve() / "shorts-fonts"
    directory.mkdir(parents=True, exist_ok=True)
    for name, relative in ASSET_PATHS.items():
        destination = directory / name
        if destination.is_file() and hashlib.sha256(destination.read_bytes()).hexdigest() == ASSET_HASHES[name]:
            continue
        with urlopen(FONT_URL + relative, timeout=15) as response:
            content = response.read(5_000_000)
        if hashlib.sha256(content).hexdigest() != ASSET_HASHES[name]:
            raise ValueError("Unexpected font file content")
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
            temp.write(content)
            pending = Path(temp.name)
        try:
            os.replace(pending, destination)
        finally:
            pending.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        install_fonts(sys.argv[1])
    except (OSError, ValueError):
        print("Pretendard could not be installed. The app will use the Windows fallback font.")
