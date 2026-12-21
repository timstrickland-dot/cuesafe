from __future__ import annotations

import hashlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from tqdm import tqdm

CHUNK = 1024 * 1024


def _hash_worker(path_str: str) -> tuple[str, str | None]:
    """Module-level worker for ProcessPoolExecutor (must be picklable)."""
    p = Path(path_str)
    return path_str, sha256_file(p)


def sha256_file(path: Path) -> str | None:
    h = hashlib.sha256()
    try:
        with path.open("rb") as f:
            while True:
                b = f.read(CHUNK)
                if not b:
                    break
                h.update(b)
        return h.hexdigest()
    except OSError:
        return None


def hash_paths_parallel(
    paths: list[Path],
    max_workers: int,
    progress: bool = True,
) -> dict[Path, str | None]:
    """Compute SHA-256 for each path; skips failures with None."""
    result: dict[Path, str | None] = {}
    if not paths:
        return result

    with ProcessPoolExecutor(max_workers=max_workers) as ex:
        futures = {ex.submit(_hash_worker, str(p)): p for p in paths}
        it = as_completed(futures)
        if progress:
            it = tqdm(it, total=len(futures), desc="SHA-256", unit="file")
        for fut in it:
            path_str, digest = fut.result()
            result[Path(path_str)] = digest
    return result
