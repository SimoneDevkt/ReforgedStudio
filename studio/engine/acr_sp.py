"""Native Revelations SP backend: process-isolated viewer and experimental builds.

The repository's global schema is never changed in the main Studio worker.
Use `audit` and `probe` to test an owned archive, including without a configured
install. Editing is enabled by default; REFORGED_ACR_EXPERIMENTAL=0 disables it.
Only validated static layouts are editable.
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
import acr_sp_edit as native


def run_viewer(action, archive, log=print, **args):
    request = dict(action=action, archive=os.path.abspath(archive), **args)
    proc = subprocess.run(
        [sys.executable, os.path.abspath(__file__), 'viewer'],
        input=json.dumps(request), capture_output=True, text=True, encoding='utf-8',
        errors='replace', env=dict(os.environ, PYTHONIOENCODING='utf-8'),
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    for line in proc.stderr.splitlines():
        log(line)
    if proc.returncode:
        raise RuntimeError(f'ACR SP {action} failed (exit {proc.returncode}): {proc.stderr.strip()[-1000:]}')
    return json.loads(proc.stdout)


def _viewer(req):
    archive = req['archive']
    if not acrlib.is_acr(archive):
        raise ValueError('Not a Revelations singleplayer world in the configured install or workspace')
    schema = native.schema_for()
    if req['action'] == 'open':
        import scene_cache
        md = mapdata.load(archive)
        if not md.meshes:
            raise RuntimeError('No meshes decoded with ACRSP.exe')
        exe = os.path.join(acrlib.root(), acrlib.EXE)
        st = os.stat(exe)
        ident = hashlib.sha256(f'{os.path.normcase(archive)}|{st.st_size}|{st.st_mtime_ns}'.encode()).hexdigest()[:16]
        fixed = None
        if native.experimental():
            from ac2editor import acr
            allowed = acr.eligible(archive)
            fixed = {e.uid for e in md.entities if e.uid not in allowed}
        cache = scene_cache.write(archive, md, tag='acr_sp_v5_' + ident + ('_edit' if native.experimental() else '_view'), fixed_uids=fixed)
        return dict(cache=cache, skipped=md.skipped)
    if req['action'] == 'climb':
        import climbview
        return climbview.climb_data(archive)
    if req['action'] == 'select_building':
        import numpy as np
        import plan
        md = mapdata.load(archive)
        selected = [bytes.fromhex(u) for u in req['uids']]
        current = {bytes.fromhex(u): np.asarray(m, dtype=np.float64).reshape(4,4) for u,m in req['current'].items()}
        removed = [bytes.fromhex(u) for u in req['removed']]
        found = plan.building_of(md, dict(spawns={}, modes={}), selected, current, removed)
        act = next((e for e in md.entities if selected and e.uid == selected[-1]), None)
        return dict(uids=[u.hex() for u in found], key=(act.group or act.name) if act else None)
    if req['action'] == 'build':
        return native.build_request(req['request'], schema)
    raise ValueError('Unknown ACR viewer command')


def write_limits(archive, path):
    """{uid: {'remove': why it can't be removed}} of a map's objects (worker command `limits`)."""
    from ac2editor import acr
    allowed = acr.eligible(archive)
    by = acr.named_by(archive, {int.from_bytes(u, 'little') for u in allowed})
    out = {struct.pack('<I', u).hex(): {'remove': f'{sorted(n for _o, n in who)[0]} refers to it'} for u, who in by.items()}
    tmp = Path(str(path) + '.tmp')
    tmp.write_text(json.dumps(out), encoding='utf-8')
    os.replace(tmp, path)


def audit(archive, exe=None):
    schema = native.schema_for(exe)
    result = native.survey(archive, schema, full=True)
    result['eligible'] = [dict(uid=u.hex(), record=r, name=n,
                              position=list(struct.unpack('<16f', m)[12:15]))
                          for u,(_,r,n,m) in result.pop('allowed').items()]
    result['schema_classes'] = len(schema.types_by_hash)
    return result


def probe(archive, output, record=None, uid=None, delta=None, exe=None):
    """Offline round-trip test; never replaces a live archive or an existing file."""
    from datafile import decompress
    from forge import Forge
    from forge_write import ArchiveImage, set_payload, write
    from mapwalk import split_prefix
    src, dest = Path(archive).resolve(), Path(output).resolve()
    if not src.is_file() or not acrlib.WORLD.fullmatch(src.name):
        raise ValueError('Select a Revelations SP world archive')
    root = acrlib.root()
    if dest.exists() or dest == src or (root and native.inside(dest, root)) or (exe and (Path(exe).parent/'DataPC.forge').is_file() and native.inside(dest, Path(exe).parent)):
        raise ValueError('Output must be a new file outside the game installation')
    if dest.suffix.lower() != '.forge':
        raise ValueError('Output must end in .forge')
    if uid is not None:
        schema = native.schema_for(exe)
        c = native.survey(src, schema)
        u = bytes.fromhex(uid)
        if u not in c['allowed']:
            raise ValueError('UID is not eligible for experimental translation; run audit')
        _, rec, name, old = c['allowed'][u]
        if record and record != rec:
            raise ValueError('UID does not belong to that record')
        mat = list(struct.unpack('<16f', old))
        for i,d in enumerate(delta):
            mat[12+i] += d
        native.translate_archive(src, dest, [dict(uid=uid, name=name, matrix=mat)], schema, census=c)
        return
    if not record:
        raise ValueError('Provide --record for a no-edit round-trip')
    with Forge(str(src)) as f:
        if f.version != 25:
            raise ValueError('Expected FORGE v25')
        matches = [r for r in f.records if r.name == record]
        if len(matches) != 1 or record == 'GlobalMetaFile':
            raise ValueError('Select a unique data record')
        r = matches[0]
        raw = f.read(r)
    payload = native.reframe(raw, decompress(split_prefix(raw)[1]))
    image = ArchiveImage.read(str(src))
    set_payload(image, r.index, payload)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        candidate = Path(tmp)/dest.name
        write(str(candidate), image)
        count = native.verify_records(src, candidate, {r.index:payload})
        import shutil
        with candidate.open('rb') as a, dest.open('xb') as b:
            shutil.copyfileobj(a,b)
    print(f'{count} record payloads verified: {dest}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('viewer')
    w = sub.add_parser('limits'); w.add_argument('archive'); w.add_argument('output')
    a = sub.add_parser('audit')
    a.add_argument('archive')
    a.add_argument('--exe')
    p = sub.add_parser('probe')
    p.add_argument('archive'); p.add_argument('output')
    p.add_argument('--exe'); p.add_argument('--record'); p.add_argument('--uid')
    p.add_argument('--delta', nargs=3, type=float)
    args = parser.parse_args()
    if args.command == 'viewer':
        req = json.load(sys.stdin)
        with contextlib.redirect_stdout(sys.stderr):
            result = _viewer(req)
        print(json.dumps(result))
    elif args.command == 'limits':
        with contextlib.redirect_stdout(sys.stderr):
            write_limits(args.archive, args.output)
    elif args.command == 'audit':
        with contextlib.redirect_stdout(sys.stderr):
            result = audit(args.archive, args.exe)
        print(json.dumps(result, indent=2))
    else:
        if (args.uid is None) != (args.delta is None):
            parser.error('--uid and --delta must be supplied together')
        probe(args.archive, args.output, args.record, args.uid, args.delta, args.exe)


if __name__ == '__main__':
    main()
