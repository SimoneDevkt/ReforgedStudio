"""The build's heavy pure steps - a collision shape's MOPP tree, a texture's DXT mip chain - cached on disk by their
input's content, and filled in parallel before a build's serial pass.

    cached(kind, fn, *args)          fn(*args), from <cache>/build/<kind>/ when the same input was seen before
    fill(kind, fn, jobs, log=print)  jobs [args]: those not cached yet computed in worker processes and stored

The key is a hash of every argument's bytes (arrays: dtype, shape and data) and the kind's VERSION, so a cached result
is the one fn would compute: an edited model has other bytes and is computed again, an unchanged one (any map, any
project) comes from disk. The build's ids and object order don't depend on the cache, so its output is the same with
it, without it, cold or warm. A result that can't be read back (a half-written file) is computed again.
"""
import hashlib
import os
import pickle
import sys
import tempfile

import numpy as np

from . import mapdata as M

ROOT = os.path.join(M.CACHE, "build")
VERSION = {"mopp": 1, "dxt": 1}
POOL_MIN = 8                 # jobs below this run here (a pool costs ~1 s to start)


def _feed(h, a):
    if isinstance(a, np.ndarray):
        a = np.ascontiguousarray(a)
        h.update(f"{a.dtype.str}{a.shape}".encode())
        h.update(a.tobytes())
    elif isinstance(a, (bytes, bytearray)):
        h.update(b"b%d:" % len(a))
        h.update(a)
    elif isinstance(a, (list, tuple)):
        h.update(b"l%d:" % len(a))
        for x in a:
            _feed(h, x)
    else:
        h.update(repr(a).encode())


def key(kind, *args):
    h = hashlib.sha1(f"{kind}/{VERSION[kind]}".encode())
    for a in args:
        _feed(h, a)
    return h.hexdigest()


def _path(kind, k):
    return os.path.join(ROOT, kind, k[:2], k + ".pkl")


def get(kind, k):
    try:
        with open(_path(kind, k), "rb") as f:
            return pickle.load(f)
    except Exception:  # noqa: BLE001 - missing or unreadable: computed again
        return None


def put(kind, k, value):
    p = _path(kind, k)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), suffix=".tmp")
        with os.fdopen(fd, "wb") as f:
            pickle.dump(value, f, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, p)                      # (whole or not at all: readers never see half a file)
    except OSError:
        pass                                    # (a full or read-only disk: the build goes on uncached)


def cached(kind, fn, *args):
    k = key(kind, *args)
    v = get(kind, k)
    if v is None:
        v = fn(*args)
        put(kind, k, v)
    return v


def _workers():
    try:
        n = int(os.environ.get("AC3_EDITOR_WORKERS", "0"))
    except ValueError:
        n = 0
    if n <= 0:
        n = max(1, (os.cpu_count() or 2) - 1)
    return 1 if "bpy" in sys.modules else n


def _run(kind, fn, k, args):
    put(kind, k, fn(*args))
    return k


def fill(kind, fn, jobs, log=print):
    """Every job's result (`fn(*args)` for args in `jobs`) on disk: the missing ones computed in worker processes.
    -> (computed, already cached). `fn` must be a module-level function (the workers import it)."""
    todo, seen, hits = [], set(), 0
    for args in jobs:
        k = key(kind, *args)
        if k in seen:
            continue
        seen.add(k)
        if os.path.exists(_path(kind, k)):
            hits += 1
        else:
            todo.append((k, args))
    n = min(_workers(), len(todo))
    if n <= 1 or len(todo) < POOL_MIN:
        for k, args in todo:
            _run(kind, fn, k, args)
    else:
        import concurrent.futures
        import multiprocessing
        from .newmodel import _bare_main
        # the heaviest first, so a big one doesn't start last and leave the other workers idle
        todo.sort(key=lambda j: -sum(a.nbytes for a in j[1] if isinstance(a, np.ndarray)))
        with _bare_main(), concurrent.futures.ProcessPoolExecutor(
                n, mp_context=multiprocessing.get_context("spawn")) as ex:
            for f in [ex.submit(_run, kind, fn, k, args) for k, args in todo]:
                f.result()
    if todo or hits:
        log(f"{kind}: {len(todo)} computed ({n} process(es)), {hits} from the cache")
    return len(todo), hits
