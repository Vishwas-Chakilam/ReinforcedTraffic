"""Run many simulations side by side without taking over the laptop."""

from __future__ import annotations

import os
from multiprocessing import get_context


def default_workers() -> int:
    """A third of the CPU threads, three at most. Each worker needs roughly 150 MB."""
    return max(1, min(3, (os.cpu_count() or 1) // 3))


def _be_polite() -> None:
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    try:
        if os.name == "nt":
            import ctypes

            kernel = ctypes.windll.kernel32
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x4000)  # below normal
        else:
            os.nice(5)
    except Exception:
        pass  # a courtesy, not a requirement


def pool(workers: int | None = None):
    return get_context("spawn").Pool(workers or default_workers(), initializer=_be_polite)


def run_all(job, items: list, workers: int | None = None, progress=None) -> list:
    """Like ``[job(x) for x in items]``, in parallel, with results in the same order."""
    workers = workers or default_workers()
    results = []
    if workers == 1 or len(items) == 1:
        for item in items:
            results.append(job(item))
            progress and progress(len(results), len(items))
        return results
    with pool(min(workers, len(items))) as p:
        for result in p.imap(job, items):
            results.append(result)
            progress and progress(len(results), len(items))
    return results
