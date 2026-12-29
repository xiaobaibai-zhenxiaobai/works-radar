"""Fetch the optional model from its publisher and verify it against the pinned release."""

import argparse
import hashlib
import tarfile
import tempfile
import urllib.request
from pathlib import Path

BASE = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + BASE + ".tar.bz2"
HASH = "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e"
FILES = {
    "model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
    "LICENSE": None,
}


def copy_and_hash(incoming, destination, limit, expected):
    checksum = hashlib.sha256()
    with destination.open("xb") as out:
        for block in iter(lambda: incoming.read(262144), b""):
            if out.tell() + len(block) > limit:
                raise ValueError("文件超出大小限制")
            checksum.update(block)
            out.write(block)
    if expected and checksum.hexdigest() != expected:
        raise ValueError("校验失败，未安装")


def install(target, offline=None):
    if target.exists() or target.is_symlink():
        raise ValueError("目标已存在，请指定新的空位置")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        package = Path(work) / "model.tar.bz2"
        with offline.open("rb") if offline else urllib.request.urlopen(URL, timeout=75) as response:
            copy_and_hash(response, package, 200_000_000, HASH)
        out = Path(work) / "verified"
        out.mkdir()
        with tarfile.open(package, "r|bz2") as bundle:
            for entry in bundle:
                for name, expected in FILES.items():
                    if entry.name == BASE + "/" + name and entry.isfile():
                        with bundle.extractfile(entry) as source:
                            copy_and_hash(source, out / name, 250_000_000, expected)
        if not all((out / name).is_file() for name in FILES):
            raise ValueError("模型文件缺失")
        out.rename(target)
        print("SenseVoice int8 verified", target)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    p.add_argument("--from-file", type=Path)
    args = p.parse_args()
    install(args.directory, args.from_file)
