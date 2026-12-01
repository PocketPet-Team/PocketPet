"""Publish a batch of named experiment files without replacing earlier results."""

import unicodedata
from pathlib import Path, PureWindowsPath

_DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{n}" for prefix in ("COM", "LPT") for n in "123456789¹²³"
}


def check_filename(name: str) -> None:
    if (
        PureWindowsPath(name).name != name
        or name in ("", ".", "..")
        or any(ch in '<>:"/\\|?*' or ord(ch) < 32 for ch in name)
        or name.split(".", 1)[0].rstrip().upper() in _DEVICE_NAMES
    ):
        raise ValueError(f"{name!r} must be a portable file name")


def write_new_files(directory: Path, files: list[tuple[str, str]]) -> list[Path]:
    paths = []
    seen = set()
    for name, _ in files:
        check_filename(name)
        key = unicodedata.normalize("NFC", name.casefold())
        path = directory / name
        if key in seen:
            raise ValueError(f"duplicate output file {name!r}")
        paths.append(path)
        seen.add(key)

    existing = [p.name for p in paths if p.exists() or p.is_symlink()]
    if existing:
        raise ValueError(
            f"{directory} already has {len(existing)} of these files, starting with {existing[0]}"
        )
    directory.mkdir(parents=True, exist_ok=True)
    created = []
    try:
        for path, (_, content) in zip(paths, files, strict=True):
            with path.open("x", encoding="utf-8", newline="") as handle:
                created.append(path)
                handle.write(content)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return paths
