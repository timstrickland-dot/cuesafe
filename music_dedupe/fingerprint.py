from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from tqdm import tqdm

try:
    import acoustid
except ImportError:
    acoustid = None  # type: ignore


def fpcalc_available() -> bool:
    if acoustid is None:
        return False
    try:
        import shutil

        return shutil.which("fpcalc") is not None
    except Exception:
        return False


def fingerprint_one(path: Path) -> tuple[Path, str | None, float | None]:
    """Return (path, fingerprint_or_none, duration_or_none)."""
    if acoustid is None:
        return path, None, None
    try:
        duration, fp = acoustid.fingerprint_file(str(path))
        return path, fp, float(duration)
    except Exception:
        return path, None, None


def fingerprint_paths_parallel(
    paths: list[Path],
    max_workers: int,
    progress: bool = True,
) -> dict[Path, tuple[str | None, float | None]]:
    """Chromaprint fingerprint for each path."""
    out: dict[Path, tuple[str | None, float | None]] = {}
    if not paths:
        return out
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(fingerprint_one, p): p for p in paths}
        it = as_completed(futs)
        if progress:
            it = tqdm(it, total=len(futs), desc="Chromaprint", unit="file")
        for fut in it:
            path, fp, dur = fut.result()
            out[path] = (fp, dur)
    return out
