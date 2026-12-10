"""AC1 SP native viewer, offline diagnostics and native experimental transforms.
Build and explicit Install are enabled by default; originals are preserved.
"""
import argparse
from collections import Counter
import contextlib
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import zlib

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
for folder in (REPO, REPO / 'forgelib', REPO / 'forgelib' / 'maps'):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

WORLD_NAMES = {
    'acre': 'Acre', 'arsuf': 'Arsuf', 'damascus': 'Damascus',
    'jerusalem': 'Jerusalem', 'kingdom': 'Kingdom', 'masyaf': 'Masyaf',
    'solomontemple': 'Solomon Temple', 'assassination_talal': 'Assassination scenes (Talal archive)',
    'flashback_paradise': 'Flashback Paradise', 'loadingroom2': 'Loading Room',
    'memory_corridor': 'Memory Corridor', 'present_room': 'Present Room',
}
EXES = ('AssassinsCreed_Dx9.exe', 'AssassinsCreed_Dx10.exe')
READERS = ('native',)
CLASSES = ('Entity', 'EntityGroup', 'Mesh', 'MeshShape', 'Material', 'TextureSet',
           'TextureMap', 'LODSelector', 'GridCellDataBlock', 'CollisionMaterial')
CLASS_HASHES = {zlib.crc32(n.encode('ascii')): n for n in CLASSES}


def world_name(path):
    name = Path(path).name.lower()
    if not name.startswith('datapc_') or not name.endswith('.forge'):
        return None
    return WORLD_NAMES.get(name[7:-6])


def experimental():
    return os.environ.get("REFORGED_AC1_EXPERIMENTAL", "1") != "0"


def installation():
    from ac3editor import games
    inst = games.profile('AC1', 'SP').install()
    return inst if inst.get('found') else None


def is_ac1(path):
    """Only archives directly under a configured AC1 root, not name heuristics."""
    inst = installation()
    if not inst or not world_name(path):
        return False
    from ac3editor.workspace import WORK
    return Path(path).resolve().parent in (Path(inst['mp_dir']).resolve(),
                                             (Path(WORK) / 'originals' / 'AC1').resolve())


def is_build_output(path):
    """Reserved AC1 build subtree; never send these archives to AC3's installer."""
    from ac3editor.workspace import WORK
    p = Path(path).resolve()
    root = (Path(WORK) / 'edits' / 'AC1').resolve()
    return bool(world_name(p) and p.parent.parent == root and p.parent.name.startswith('ac1_'))


def list_maps():
    inst = installation()
    if not inst:
        return []
    from ac3editor.workspace import WORK
    return [dict(path=str((Path(WORK)/'originals'/'AC1'/p.name).resolve() if (Path(WORK)/'originals'/'AC1'/p.name).is_file() else p.resolve()), title=world_name(p), source='AC1 SP (experimental editor)' if experimental() else 'AC1 SP (native read-only viewer)',
                 kind='ac1_sp', section="Assassin's Creed (Director's Cut)", tag='AC1 SP',
                 game='AC1', edition='SP', library=False)
            for p in sorted(Path(inst['mp_dir']).iterdir()) if p.is_file() and world_name(p)]


def executable(exe=None):
    if exe is None:
        inst = installation()
        if not inst:
            raise FileNotFoundError('Configure AC1 in File > Settings, or supply --exe')
        exe = Path(inst['mp_dir']) / EXES[0]
    exe = Path(exe).resolve()
    if exe.name.lower() not in {x.lower() for x in EXES} or not exe.is_file():
        raise ValueError('Select the original AC1 DX9 or DX10 executable, not the launcher')
    return exe


def record_rows(raw):
    from ac1_native import decode_chunked, rows
    return 'ac1-directory8', [(r.serial,r.kind,r.name.encode('latin1'),r.body,None,
                              struct.unpack_from('<I',r.raw,4)[0]) for r in rows(decode_chunked(raw))]


def scope_cache(archive, exe, reader):
    """Child only: keep AC1/AC2/ACR caches and textures completely separate."""
    from ac3editor import mapdata
    from ac3editor.workspace import WORK
    a, e = Path(archive).resolve(), Path(exe).resolve()
    ast, est = a.stat(), e.stat()
    identity = hashlib.sha256(f'{a}|{ast.st_size}|{ast.st_mtime_ns}|{e}|{est.st_size}|{est.st_mtime_ns}|{reader}'.encode()).hexdigest()[:24]
    cache = Path(WORK) / 'cache' / 'AC1' / 'SP' / identity
    cache.mkdir(parents=True, exist_ok=True)
    mapdata.CACHE = str(cache)
    return cache, identity


def read_schema(exe):
    # Reflection metadata only: AC1 has different root/pointer/array encodings.
    from ac1_reflection import scan
    return scan(exe)


def audit(archive, exe=None, max_records=0, sample_per_class=20):
    from forge import Forge
    archive = Path(archive).resolve()
    if not world_name(archive) or not archive.is_file():
        raise ValueError('Select an original AC1 world archive')
    exe = executable(exe)
    with archive.open('rb') as f:
        header = f.read(32)
    report = dict(archive=str(archive), size=archive.stat().st_size, exe=str(exe),
                  header_hex=header.hex(), version=struct.unpack_from('<I', header, 9)[0] if len(header)>=13 and header[:9]==b'scimitar\0' else None)
    names=dict(CLASS_HASHES)
    try:
        sr=read_schema(exe)
        names.update({h:t['name'] for h,t in sr['types'].items()})
        report['schema']={k:v for k,v in sr.items() if k!='types'}
        report['schema']['codec_validated']=False
    except Exception as exc:
        report['schema_error'] = f'{type(exc).__name__}: {exc}'
    counts, framing=Counter(),Counter()
    errors=[];scanned=0
    try:
        with Forge(str(archive)) as f:
            report.update(records=len(f.records), index_offset=f.index_offset, cells=sum(r.name.startswith('Cell') and r.name.endswith('_DataBlock') for r in f.records))
            for rec in f.records:
                if rec.name=='GlobalMetaFile':continue
                if max_records and scanned>=max_records:break
                scanned+=1
                try:
                    layout, rows=record_rows(f.read(rec))
                except Exception as exc:
                    framing['unreadable']+=1
                    if len(errors)<30:errors.append(dict(record=rec.name,error=f'{type(exc).__name__}: {exc}'))
                    continue
                framing[layout]+=1
                for _serial,kind,_name,_body,_filter,_size in rows:
                    counts[names.get(kind,f'0x{kind:08X}')]+=1
    except Exception as exc:
        report['archive_error']=f'{type(exc).__name__}: {exc}'
    report.update(scanned=scanned,framing=dict(framing),objects=sum(counts.values()),classes=dict(counts),record_errors=errors)
    return report


def verify_scene(md):
    """Basic sanity gate, not evidence of full format compatibility."""
    import numpy as np
    visible = [e for e in md.entities if e.mesh in md.meshes]
    if not visible:
        raise ValueError('No linked entity meshes: candidate reader is not compatible with this archive')
    for e in visible:
        mat = np.asarray(e.matrix, dtype=np.float64).reshape(4,4)
        if not np.isfinite(mat).all() or not np.allclose(mat[:,3], (0,0,0,1), atol=1e-3):
            raise ValueError(f'Invalid transform for {e.name}')
    for name, verts, tris in md.meshes.values():
        if not len(verts) or not len(tris) or not np.isfinite(verts).all() or tris.min()<0 or tris.max()>=len(verts):
            raise ValueError(f'Invalid geometry for {name}')
    return len(visible)


def viewer(req):
    archive = req['archive']
    if not is_ac1(archive) or not world_name(archive):
        raise ValueError('Select a world inside your configured AC1 installation')
    if req.get('action') == 'climb':
        from ac1_climb import climb_data
        return climb_data(archive)
    if req.get('action') != 'open':
        raise ValueError('Unknown AC1 viewer action')
    exe = executable()
    cache, ident = scope_cache(archive, exe, 'native-v4')
    import ac1_native
    import scene_cache
    md = ac1_native.load(archive, cache)
    visible = verify_scene(md)
    tag = 'ac1_native_v4_' + ident
    editable_count = 0
    if experimental():
        from ac1_build import eligible
        allowed = eligible(archive, member_types={h: t['name'] for h, t in read_schema(exe)['types'].items()})
        for e in md.entities:
            if e.uid in allowed and e.mesh in md.meshes:
                e.components = ['AC1 experimental static']
                editable_count += 1
        tag += '_edit_v10'
    path = scene_cache.write(archive, md, tag=tag)
    return dict(cache=path, skipped=md.skipped, visible=visible, reader='native-v4', editable=editable_count)


def limits_file(archive):
    """Where the answer of `limits` is kept: one per map file, game and version of this code."""
    from ac3editor.workspace import WORK
    parts = ['v1']
    for p in (Path(archive).resolve(), executable(), executable().parent / 'DataPC.forge'):
        st = p.stat()
        parts.append(f'{p}|{st.st_size}|{st.st_mtime_ns}')
    return Path(WORK) / 'cache' / 'AC1' / 'limits' / (hashlib.sha256('\n'.join(parts).encode()).hexdigest()[:24] + '.json')


_limits = {}        # {file: (the child process working it out, its log)}


def limits(archive):
    """What can't be done to the objects of a map (ac1_build.limits): {'ready': bool, 'objects': {...}}. The first time
    takes about a minute, in a child process: ask again until it is ready."""
    path = limits_file(archive)
    if path.is_file():
        return dict(ready=True, objects=json.loads(path.read_text(encoding='utf-8')))
    p = _limits.get(path)
    if p is None:
        p = _limits[path] = subprocess.Popen([sys.executable, __file__, 'limits', os.path.abspath(archive)],
                                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding='utf-8',
                                             errors='replace', env=dict(os.environ, PYTHONIOENCODING='utf-8'),
                                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if p.poll() is not None and not path.is_file():
        raise RuntimeError(f'AC1: {p.stderr.read().strip()[-400:]}')
    return dict(ready=False)


def write_limits(archive):
    from ac1_build import limits as work_out
    path = limits_file(archive); exe = executable()
    shared = [p for p in (exe.parent / n for n in ('DataPC.forge', 'DataPC_Common.forge', 'DataPC_Extra.forge')) if p.is_file()]
    out = work_out(archive, shared, exe)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(out), encoding='utf-8')
    os.replace(tmp, path)


def run_viewer(action, archive, log=print):
    reader = 'native'
    req = dict(action=action, archive=os.path.abspath(archive), reader=reader)
    proc = subprocess.run([sys.executable, __file__, 'viewer'], input=json.dumps(req),
                          capture_output=True, text=True, encoding='utf-8', errors='replace',
                          env=dict(os.environ, PYTHONIOENCODING='utf-8'),
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    for line in proc.stderr.splitlines():
        log(line)
    if proc.returncode:
        raise RuntimeError(f'AC1 native reader failed: {proc.stderr.strip()[-1200:]}')
    return json.loads(proc.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    a = sub.add_parser('audit')
    a.add_argument('archive')
    a.add_argument('--exe')
    a.add_argument('--max-records', type=int, default=0)
    a.add_argument('--sample-per-class', type=int, default=20, help='Deprecated compatibility option; no AC3 codec probes are run')
    sub.add_parser('viewer')
    sub.add_parser('limits').add_argument('archive')
    m = sub.add_parser('probe-move', help='Offline only: create a separate experimental archive')
    m.add_argument('archive')
    m.add_argument('dest')
    m.add_argument('uid')
    m.add_argument('delta', nargs=3, type=float)
    m.add_argument('--yaw', type=float, default=0, help='Experimental world-Z rotation in degrees, max 15')
    args = parser.parse_args()
    if args.command == 'limits':
        with contextlib.redirect_stdout(sys.stderr):
            write_limits(args.archive)
        result = {}
    elif args.command == 'viewer':
        req = json.load(sys.stdin)
        with contextlib.redirect_stdout(sys.stderr):
            result = viewer(req)
    elif args.command == 'probe-move':
        from ac1_native import probe_move
        result = probe_move(args.archive, args.dest, args.uid, args.delta, yaw=args.yaw)
    else:
        if args.max_records < 0 or args.sample_per_class < 0:
            parser.error('Limits must be non-negative')
        with contextlib.redirect_stdout(sys.stderr):
            result = audit(args.archive, args.exe, args.max_records, args.sample_per_class)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
