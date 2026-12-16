"""Round-trip the exported atlas, native GIFs and Cortex-M renderer on the host."""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
WIDTH, HEIGHT = 144, 168
STRIDE = WIDTH // 8
Panel = ctypes.c_uint8 * (STRIDE * HEIGHT)


def panel_bytes(sprite):
    packed = bytearray([0xA5] * (STRIDE * HEIGHT))
    for y in range(96):
        for x in range(128):
            dest = (28 + y) * STRIDE + (8 + x) // 8
            mask = 1 << (x % 8)
            if sprite.getpixel((x // 2, y // 2)):
                packed[dest] |= mask
            else:
                packed[dest] &= ~mask
    return packed


def verify(draw):
    manifest = json.loads((ROOT / "atlas.json").read_text())
    count = 0
    with Image.open(ROOT / "atlas.png") as atlas:
        assert atlas.mode == "1"
        for clip_id, (key, clip) in enumerate(manifest["clips"].items()):
            elapsed = 0
            durations = clip["duration_ms"]
            assert all(t > 0 for t in durations[:-1]) and durations[-1] == 0
            with Image.open(ROOT / "previews" / f"{key}.gif") as gif:
                assert gif.size == (WIDTH, HEIGHT) and gif.n_frames == len(durations)
                for col, duration in enumerate(durations):
                    x, y = col * 64, clip["row"] * 48
                    sprite = atlas.crop((x, y, x + 64, y + 48))
                    gif.seek(col)
                    area = gif.convert("1").crop((8, 28, 136, 124))
                    assert (
                        area.tobytes()
                        == sprite.resize((128, 96), Image.Resampling.NEAREST).tobytes()
                    ), key
                    if duration:
                        assert gif.info["duration"] == duration, key
                    expected = panel_bytes(sprite)
                    for when in (
                        elapsed,
                        elapsed + duration - 1 if duration else 0xFFFFFFFF,
                    ):
                        buf = Panel(*([0xA5] * len(expected)))
                        delay = draw(buf, clip_id, when)
                        assert bytes(buf) == expected, (key, col, when)
                        assert delay == (elapsed + duration - when if duration else 0)
                    elapsed += duration
                    count += 1
    untouched = Panel(*([0xA5] * (STRIDE * HEIGHT)))
    for invalid in (-1, len(manifest["clips"])):
        assert draw(untouched, invalid, 0) == 0
        assert all(byte == 0xA5 for byte in untouched)
    assert draw(None, 0, 0) == 0
    print(
        f"{len(manifest['clips'])} clips, {count} beats: pixels, margins, timing and holds match."
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        library = Path(temp) / "inky.so"
        subprocess.run(
            [
                os.environ.get("CC", "cc"),
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-pedantic",
                "-fPIC",
                "-dynamiclib" if sys.platform == "darwin" else "-shared",
                str(ROOT / "inky.c"),
                "-o",
                str(library),
            ],
            check=True,
        )
        draw = ctypes.CDLL(str(library)).inky_draw
        draw.argtypes = [ctypes.POINTER(ctypes.c_uint8), ctypes.c_int, ctypes.c_uint32]
        draw.restype = ctypes.c_uint16
        verify(draw)
