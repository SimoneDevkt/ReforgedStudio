"""Revelations SP builds: the AC2 / Brotherhood builder (ac2editor/scenebuild.py, layout "acr_sp") with Revelations'
own checks (ac2editor/acr.py), and the manifest acr_sp_edit.install_build asks for.

Copies, moves and the map's own models are its own objects (their collision and climbing too); any other Library model
is built into the map as on an AC2 / Brotherhood map.
"""
import json
import os
import shutil
import struct
from pathlib import Path

import numpy as np

import acrlib
import acr_sp_edit as native
from ac3editor.workspace import WORK

UNSUPPORTED = ("regions", "sculpts", "routes", "nav_areas", "climbable", "climbable_outside", "spawns",
               "map_settings", "boundaries")


def _same_map(path, src):
    return os.path.basename(path).lower() == os.path.basename(src).lower() and acrlib.is_acr(path)


def stock_copies(src, log=print):
    """scenebuild.build's `stock`: placements of the map's own models -> copies of their objects."""
    from ac2editor import ac2data, acr

    def split(places):
        mine = [p for p in places if "|" in p.get("key", "") and _same_map(p["key"].rpartition("|")[0], src)]
        if not mine:
            return places, []
        md = ac2data.load(str(src), log=lambda *_a: None, layout=acr.LAYOUT)
        allowed = acr.eligible(str(src))
        by_mesh = {}
        for e in md.entities:
            if e.uid in allowed and e.mesh is not None:
                by_mesh.setdefault(e.mesh, []).append(e)
        rest, copies = [], []
        for p in places:
            found = None
            if p in mine and not p.get("path") and p.get("climb", "native") == "native":
                mesh, _, uid = p["key"].rpartition("|")[2].partition("#")
                M4 = np.asarray(p["matrix"], np.float64).reshape(4, 4)
                try:
                    options = [e for e in by_mesh.get(bytes.fromhex(mesh), ()) if not uid or e.uid.hex() == uid]
                except ValueError:      # (a cut model)
                    options = []
                best = None
                for e in options:
                    old = np.asarray(e.matrix, np.float64).reshape(4, 4)
                    rel = np.linalg.inv(old[:3, :3]) @ M4[:3, :3]
                    solid = allowed[e.uid][2]
                    size = float(np.cbrt(np.linalg.det(rel)))      # (evenly resized: still a copy of it)
                    if size <= 0 or not np.allclose(rel @ rel.T, np.eye(3) * size * size, atol=2e-3 * size * size) or solid != bool(p.get("solid", True)) and len(options) == 1 and solid:
                        continue        # (another size, or collision turned off: built as a model)
                    rank = (solid != bool(p.get("solid", True)), float(np.linalg.norm(old[3, :3] - M4[3, :3])))
                    if best is None or rank < best[0]:
                        best = (rank, e)
                found = best and best[1]
            if found is None:
                rest.append(p)
            else:
                copies.append(dict(uid=found.uid.hex(), matrix=list(p["matrix"]), name=p.get("name", found.name)))
        return rest, copies
    return split


def build_request(req, log=print):
    from ac2editor import acr, scenebuild
    if not native.experimental():
        raise RuntimeError("Experimental ACR SP builds are disabled")
    bad = dropped = [k for k in UNSUPPORTED if req.get(k)]
    if bad:
        log("Revelations: not supported yet, left out: " + ", ".join(bad))
        req = {k: v for k, v in req.items() if k not in bad}
    src = native.original_path(req["archive"])
    requested = Path(req["archive"]).resolve()
    if requested != Path(src).resolve():
        if requested != native.live_path(src.name).resolve() or native.digest(requested) != native.digest(src):
            raise ValueError("Open the original archive before building")
    before = native.digest(src)
    root = Path(WORK) / "builds" / "ACR" / "SP"
    root.mkdir(parents=True, exist_ok=True)
    stock = {p["key"].rpartition("|")[0] for p in req.get("places") or [] if "|" in p.get("key", "")}
    res = scenebuild.build(dict(req, archive=str(src)), log=log, out_root=str(root),
                           stock=stock_copies(src, log) if stock else None)
    dest = Path(res["dest"])
    try:
        ok, lines = scenebuild.verify(
            str(dest), res.get("placed") or [], log=log, layout=acr.LAYOUT,
            new_mats=res.pop("_new_mats", None), new_shapes=res.pop("_new_shapes", None),
            moves=res.pop("_ac2_moves", None), removes=res.pop("_ac2_removes", None),
            copies=res.pop("_ac2_copies", None), carriers=res.pop("_ac2_carriers", None))
        bad = acr.check_objects(str(src), str(dest))
        lines.append("objects decoded with ACRSP.exe's own types: " + (f"{len(bad)} BAD {bad[:4]}" if bad else "OK"))
        if native.digest(src) != before:
            raise ValueError("Source changed during build")
    except BaseException:
        shutil.rmtree(dest.parent, ignore_errors=True)
        raise
    res.setdefault("warnings", []).extend(f"{k.replace('_', ' ')}: not supported in Revelations, left out" for k in dropped)
    ok = ok and not bad
    for k in [k for k in res if k.startswith("_")]:
        res.pop(k)
    if ok:
        (dest.parent / native.MANIFEST).write_text(json.dumps(dict(
            game="ACR", edition="SP", name=src.name, verified=True, source_sha256=before,
            build_sha256=native.digest(dest)), indent=2), encoding="utf-8")
    res.update(verified=ok, checks=lines, plugs=[])
    return res
