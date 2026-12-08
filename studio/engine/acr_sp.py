"""Native Revelations SP reader and experimental FORGE write probe.

The Studio runs viewer operations in a separate process because mapdata's
schema is process-global. The probe never installs a build or overwrites a file.
"""
import argparse
import contextlib
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import acrlib
from ac3editor import mapdata


def run_viewer(action, archive, log=print, **args):
    request = dict(action=action, archive=os.path.abspath(archive), **args)
    proc = subprocess.run(
        [sys.executable, os.path.abspath(__file__), "viewer"],
        input=json.dumps(request), capture_output=True, text=True, encoding="utf-8",
        errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    for line in proc.stderr.splitlines():
        log(line)
    if proc.returncode:
        raise RuntimeError(f"ACR SP {action} failed (exit {proc.returncode})")
    return json.loads(proc.stdout)


def _viewer(req):
    archive = req["archive"]
    if not acrlib.is_acr(archive):
        raise ValueError("Not a Revelations singleplayer world in the configured install")
    acrlib.use_schema()
    if req["action"] == "open":
        import scene_cache
        md = mapdata.load(archive)
        if not md.meshes:
            raise RuntimeError("No meshes decoded with ACRSP.exe")
        # Include archive path and executable revision in the scene cache namespace.
        exe = os.path.join(acrlib.root(), acrlib.EXE)
        st = os.stat(exe)
        ident = hashlib.sha256(f"{os.path.normcase(archive)}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:16]
        cache = scene_cache.write(archive, md, tag="acr_sp_" + ident)
        return dict(cache=cache, skipped=md.skipped)
    if req["action"] == "climb":
        import climbview
        return climbview.climb_data(archive)
    if req["action"] == "select_building":
        import numpy as np
        import plan
        md = mapdata.load(archive)
        selected = [bytes.fromhex(u) for u in req["uids"]]
        current = {bytes.fromhex(u): np.asarray(m, dtype=np.float64).reshape(4, 4)
                   for u, m in req["current"].items()}
        removed = [bytes.fromhex(u) for u in req["removed"]]
        found = plan.building_of(md, dict(spawns={}, modes={}), selected, current, removed)
        act = next((e for e in md.entities if selected and e.uid == selected[-1]), None)
        return dict(uids=[u.hex() for u in found], key=(act.group or act.name) if act else None)
    raise ValueError("Unknown ACR viewer command")


def reframe(raw, plain):
    """Recompress preserving the exact original external-link prefix."""
    from datafile import compress, decompress
    from mapwalk import split_prefix, first_chunk, walk
    pairs, _ = split_prefix(raw)
    prefix_end = 4 + 8 * len(pairs)
    walk(plain)
    result = raw[:prefix_end] + compress(plain, first_chunk=first_chunk(plain), pack=True)[4:]
    new_pairs, packed = split_prefix(result)
    if new_pairs != pairs or decompress(packed) != plain:
        raise ValueError("Record round-trip failed")
    return result


def translate_visual(plain, uid, delta, codec, schema):
    """Experimental translation of exactly one top-level visual-only Entity.

    No physical, mission, merged or climbing objects are accepted. This is a
    diagnostic for the codec/writer, NOT the production map builder.
    """
    import math
    from mapwalk import walk, rebuild, object_bytes, NO_FILTER
    from transplant import object_at
    if len(uid) != 4 or len(delta) != 3 or not all(math.isfinite(x) for x in delta):
        raise ValueError("Invalid UID or delta")
    if not 0 < math.sqrt(sum(x*x for x in delta)) <= 1:
        raise ValueError("Probe requires a nonzero translation of at most 1 metre")
    entries, table = walk(plain)
    rows = []
    found = 0
    for off, size, serial, filt in entries:
        obj = object_at(plain, off, size)
        body = obj["body"]
        if schema.name_of(obj["type"]) == "Entity" and body[:6] == b"\x00\x01" + uid:
            root = codec.decode(body)
            if codec.encode(root) != body:
                raise ValueError("Entity is not byte-exact under the ACR codec")
            ent = root.obj
            comps = [mapdata._obj(c) for c in ent.fields.get("Components", [])]
            if not comps or any(c is None or schema.name_of(c.type_hash) != "Visual" for c in comps):
                raise ValueError("Only visual-only entities are supported by this probe")
            old = ent.fields["GlobalMatrix"]
            matrix = list(struct.unpack("<16f", old))
            if not all(math.isfinite(v) for v in matrix) or abs(matrix[15]-1) > 1e-4:
                raise ValueError("Invalid original transform")
            for i, d in enumerate(delta):
                matrix[12+i] += d
            new = struct.pack("<16f", *matrix)
            if new == old or body.count(old) != 1:
                raise ValueError("Matrix not uniquely patchable")
            ent.fields["GlobalMatrix"] = new
            encoded = codec.encode(root)
            if encoded != body.replace(old, new, 1):
                raise ValueError("Encoder changed bytes outside the matrix")
            if codec.decode(encoded).obj.fields["GlobalMatrix"] != new:
                raise ValueError("Matrix verification failed")
            raw_obj = object_bytes(obj, encoded)
            found += 1
        else:
            raw_obj = plain[off:off+size]
        rows.append((serial, raw_obj, None if filt == NO_FILTER else filt))
    if found != 1:
        raise ValueError(f"Expected one top-level Entity, found {found}")
    return rebuild(rows, table)


def probe(archive, output, record, uid=None, delta=None):
    """Rebuild one record and verify every record payload against the source."""
    from datafile import decompress
    from forge import Forge
    from forge_write import ArchiveImage, set_payload, write
    from mapwalk import split_prefix
    if not acrlib.is_acr(archive):
        raise ValueError("Select an ACR SP world in the configured installation")
    source = Path(archive).resolve()
    output = Path(output).resolve()
    if output.exists() or output == source or Path(acrlib.root()).resolve() in output.parents:
        raise ValueError("Output must be a new file outside the game installation")
    if output.suffix.lower() != ".forge":
        raise ValueError("Output must end in .forge")
    with Forge(str(source)) as f:
        if f.version != 25:
            raise ValueError(f"Unexpected FORGE version {f.version}")
        matches = [r for r in f.records if r.name == record]
        if len(matches) != 1 or record == "GlobalMetaFile":
            raise ValueError("Select a unique data record, not GlobalMetaFile")
        r = matches[0]
        raw = f.read(r)
    plain = decompress(split_prefix(raw)[1])
    if uid is not None:
        if not record.startswith("Cell") or not record.endswith("_DataBlock"):
            raise ValueError("Translation probe requires a cell record")
        schema = acrlib.use_schema()
        plain = translate_visual(plain, bytes.fromhex(uid), delta, mapdata.Codec(schema), schema)
    payload = reframe(raw, plain)
    image = ArchiveImage.read(str(source))
    set_payload(image, r.index, payload)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        candidate = Path(temp) / output.name
        write(str(candidate), image)
        with Forge(str(source)) as a, Forge(str(candidate)) as b:
            if a.version != b.version or len(a.records) != len(b.records):
                raise ValueError("Archive structure changed")
            for before, after in zip(a.records, b.records):
                if (before.index, before.name, before.uid, before.next_index, before.prev_index) != (
                    after.index, after.name, after.uid, after.next_index, after.prev_index
                ):
                    raise ValueError("Archive record identity changed")
                expected = payload if before.index == r.index else a.read(before)
                if b.read(after) != expected:
                    raise ValueError(f"Unexpected payload change in {after.name}")
        # Exclusive destination creation avoids replacing an existing backup/build.
        import shutil
        with candidate.open("rb") as src, output.open("xb") as dst:
            shutil.copyfileobj(src, dst)
    print(f"Verified payloads: {output} (not installed; in-game validation still required)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("viewer")
    p = sub.add_parser("probe")
    p.add_argument("archive")
    p.add_argument("output")
    p.add_argument("--record", required=True)
    p.add_argument("--uid")
    p.add_argument("--delta", nargs=3, type=float)
    args = parser.parse_args()
    if args.command == "viewer":
        req = json.load(sys.stdin)
        with contextlib.redirect_stdout(sys.stderr):
            result = _viewer(req)
        print(json.dumps(result))
    else:
        if (args.uid is None) != (args.delta is None):
            parser.error("--uid and --delta must be supplied together")
        probe(args.archive, args.output, args.record, args.uid, args.delta)


if __name__ == "__main__":
    main()
