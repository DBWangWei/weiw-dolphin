"""Rebuild the offline viewer archive from the pinned Mozilla npm distribution."""

import base64
import hashlib
import io
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

VERSION = "6.5.438"
DIGEST = "vg8Pw1x+AFKy4AMDvhuWl5cOYV8d698UoEANoFFhc79hqXDnZQqnOXoxw3HG907WHOg1JYOvLhP756boddFxpA=="
URL = f"https://registry.npmjs.org/pdfjs-dist/-/pdfjs-dist-{VERSION}.tgz"
ROOT = Path(__file__).resolve().parents[1]


def build(data):
    if hashlib.sha512(data).digest() != base64.b64decode(DIGEST):
        raise ValueError("Unexpected pdfjs-dist tarball")
    with (
        tarfile.open(fileobj=io.BytesIO(data)) as source,
        zipfile.ZipFile(ROOT / "frontend/pdfjs.zip", "w") as dest,
    ):
        for entry in sorted(source, key=lambda entry: entry.name):
            name = entry.name.removeprefix("package/")
            if not entry.isfile():
                continue
            if name in ("legacy/build/pdf.min.mjs", "legacy/build/pdf.worker.min.mjs"):
                name = name.split("/")[-1]
            elif name.startswith(("cmaps/", "standard_fonts/", "iccs/", "wasm/")):
                if "quickjs" in name.lower():
                    continue  # No PDF JavaScript sandbox or execution.
            elif name not in ("LICENSE", "package.json"):
                continue
            dest.writestr(
                zipfile.ZipInfo(name),
                source.extractfile(entry).read(),
                zipfile.ZIP_DEFLATED,
            )


if __name__ == "__main__":
    if len(sys.argv) > 1:
        build(Path(sys.argv[1]).read_bytes())
    else:
        with urllib.request.urlopen(URL, timeout=60) as response:
            build(response.read())
