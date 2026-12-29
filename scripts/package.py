"""Package a tested x64 build, offline guide and notices. No network or article data."""

from __future__ import annotations

import argparse
import base64
import hashlib
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.5.0"
APP = "拾页内容分析版.exe"
STEM = f"WePagePick-v{VERSION}"
ARCHIVE = f"{STEM}-windows-x64.zip"
NOTICES = (
    "GPL-3.0-only.txt", "LGPL-3.0-only.txt", "Python.txt", "beautifulsoup4.txt",
    "charset-normalizer.txt", "pillow.txt", "pyinstaller.txt", "reportlab.txt",
    "soupsieve.txt", "typing_extensions.txt", "xlsxwriter.txt",
)


def offline_guide() -> bytes:
    docs = ROOT / "docs"
    html = (docs / "guide.html").read_text(encoding="utf-8")

    def embed(match: re.Match) -> str:
        data = (docs / "images" / match[1]).read_bytes()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(f"Expected a PNG illustration: {match[1]}")
        return 'src="data:image/png;base64,' + base64.b64encode(data).decode("ascii") + '"'

    html, count = re.subn(r'src="images/([\w-]+\.png)"', embed, html)
    if count != 7 or 'src="images/' in html or f"拾页 {VERSION}" not in html:
        raise ValueError("Check the guide version and screenshots before packaging.")
    html = html.replace("img-src 'self' data:", "img-src data:")
    return html.replace("\n", "\r\n").encode("utf-8")


def portable_notes() -> bytes:
    text = (ROOT / "docs" / "portable.md").read_text(encoding="utf-8")
    text = re.sub(r"^#{1,2} ", "", text, flags=re.MULTILINE)
    return text.replace("\n", "\r\n").encode("utf-8-sig")


def contents(app: Path) -> dict[str, bytes]:
    data = app.read_bytes()
    if not (data.startswith(b"MZ") and data[0x3C:0x40]):
        raise ValueError("Expected a Windows executable.")
    offset = int.from_bytes(data[0x3C:0x40], "little")
    if data[offset:offset + 6] != b"PE\0\0\x64\x86":
        raise ValueError("Expected a Windows x64 executable.")
    if ("FileVersion\0".encode("utf-16-le") not in data
            or (VERSION + "\0").encode("utf-16-le") not in data):
        raise ValueError("The executable does not match the release version.")
    files = {
        APP: data,
        "拾页内容分析版使用说明.html": offline_guide(),
        "换机与续传说明.txt": portable_notes(),
    }
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "docs/build.md"):
        files[name] = (ROOT / name).read_bytes()
    for name in NOTICES:
        files[f"licenses/{name}"] = (ROOT / "licenses" / name).read_bytes()
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=ROOT / ".build-env" / "dist" / APP)
    parser.add_argument("--destination", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    target = args.destination / ARCHIVE
    sums = args.destination / "SHA256SUMS.txt"
    if target.exists() or sums.exists():
        parser.error("Choose a new destination. Existing release files will not be replaced.")
    files = contents(args.app)
    args.destination.mkdir(parents=True, exist_ok=True)
    # Keep archive dates and permissions stable across machines.
    with ZipFile(target, "x") as archive:
        for name, content in files.items():
            item = ZipInfo(f"{STEM}/{name}", date_time=(2026, 12, 29, 0, 0, 0))
            item.create_system = 3
            item.external_attr = (0o100755 if name == APP else 0o100644) << 16
            archive.writestr(item, content, compress_type=ZIP_DEFLATED, compresslevel=6)
    with ZipFile(target) as archive:
        if set(archive.namelist()) != {f"{STEM}/{name}" for name in files}:
            raise RuntimeError("Unexpected package contents.")
        for name, expected in files.items():
            if archive.read(f"{STEM}/{name}") != expected:
                raise RuntimeError(f"Failed to verify {name}")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    with sums.open("x", encoding="ascii", newline="\n") as file:
        file.write(f"{digest}  {target.name}\n")
    print(f"{target}\nSHA256 {digest}")


if __name__ == "__main__":
    main()
