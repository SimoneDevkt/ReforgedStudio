"""Transactional AC1 SP install/restore. Build hashes are required; never write shared archives."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

MANIFEST = 'ac1-sp-build.json'


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def roots():
    import ac1_sp
    from ac3editor.workspace import WORK
    inst = ac1_sp.installation()
    if not inst:
        raise FileNotFoundError('Configure Assassin\'s Creed in File > Settings')
    return Path(inst['mp_dir']).resolve(), Path(WORK).resolve()


def paths(name):
    import ac1_sp
    if Path(name).name != name or not ac1_sp.world_name(name):
        raise ValueError('Not a recognized AC1 SP map')
    game, work = roots()
    live = game / name
    saved = work / 'originals' / 'AC1' / name
    if not live.is_file() or live.resolve().parent != game or saved.resolve().parent != saved.parent:
        raise ValueError('Invalid live/backup map path')
    return live, saved


def running_check():
    import ac1_sp
    # Fail closed if process enumeration on Windows fails. Both renderers use the same maps.
    if os.name == 'nt':
        r = subprocess.run(['tasklist', '/FO', 'CSV', '/NH'], capture_output=True,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=True)
        if any(exe.encode('ascii').lower() in r.stdout.lower() for exe in ac1_sp.EXES):
            raise RuntimeError('Close AC1 DX9/DX10 before changing game files')


def atomic_copy(src, dst):
    dst = Path(dst); dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=dst.name+'.', suffix='.part', dir=dst.parent)
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        if digest(src) != digest(tmp):
            raise IOError('Copy verification failed')
        os.replace(tmp, dst)
    finally:
        Path(tmp).unlink(missing_ok=True)


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name+'.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def original_path(archive):
    live, saved = paths(Path(archive).name)
    return saved if saved.is_file() else live


def build_request(req, log=print):
    from ac1_build import build
    import ac1_sp
    if not ac1_sp.experimental():
        raise RuntimeError('AC1 editing disabled')
    live, saved = paths(Path(req['archive']).name)
    src = saved if saved.is_file() else live
    requested = Path(req['archive']).resolve()
    if requested != src.resolve() and (requested != live.resolve() or digest(requested) != digest(src)):
        raise ValueError('Open the original AC1 map before building')
    game, work = roots()
    out = work / 'edits' / 'AC1'
    if out.resolve() == game or game in out.resolve().parents:
        raise ValueError('Workspace must be outside the game installation')
    before = digest(src)
    shared = [p for p in game.glob('DataPC*.forge') if p.name.lower() in {'datapc.forge','datapc_common.forge','datapc_extra.forge'}]
    if (req.get('copies') or req.get('removes') or req.get('places')) and not (game/'DataPC.forge').is_file():
        raise ValueError('DataPC.forge is required for UID/reference census')
    res = build(dict(req, archive=str(src)), out, log=log, shared=shared, exe=ac1_sp.executable(), aliases=(requested, live, saved))
    dst = Path(res['dest'])
    if digest(src) != before or not res['verified']:
        raise ValueError('Source changed or build not verified')
    atomic_json(dst.parent / MANIFEST, dict(game='AC1', edition='SP', name=dst.name,
                verified=True, source_sha256=before, build_sha256=digest(dst)))
    return res


def install(dest, log=print):
    import ac1_sp
    if not ac1_sp.experimental():
        raise RuntimeError('AC1 editing disabled')
    running_check()
    dest = Path(dest).resolve(); _, work = roots()
    root = (work / 'edits' / 'AC1').resolve()
    if dest.parent.parent != root or not dest.parent.name.startswith('ac1_'):
        raise ValueError('Not an AC1 workspace build')
    m = json.loads((dest.parent / MANIFEST).read_text(encoding='utf-8'))
    if (m.get('game'), m.get('edition'), m.get('name'), m.get('verified')) != ('AC1','SP',dest.name,True) or digest(dest) != m.get('build_sha256'):
        raise ValueError('Invalid build manifest/hash')
    live, saved = paths(dest.name)
    if not saved.exists():
        if digest(live) != m['source_sha256']:
            raise ValueError('Live source changed since build')
        atomic_copy(live, saved)
    if digest(saved) != m['source_sha256']:
        raise ValueError('Build does not match the saved original')
    marker = saved.with_suffix(saved.suffix + '.installed.json')
    hashes = json.loads(marker.read_text(encoding='utf-8'))['hashes'] if marker.is_file() else []
    live_hash = digest(live)
    if live_hash not in [m['source_sha256'], *hashes]:
        raise ValueError('Unrecognized live modification; refusing to overwrite it')
    atomic_json(marker, {'hashes': list(dict.fromkeys([*hashes, live_hash, m['build_sha256']]))})
    running_check(); atomic_copy(dest, live)
    atomic_json(marker, {'hashes':[m['build_sha256']]})
    log(f'AC1: installed {live.name}, original saved at {saved}')
    return dict(live=str(live))


def restore(archive):
    running_check(); live, saved = paths(Path(archive).name)
    if not saved.is_file():
        raise FileNotFoundError('No saved AC1 original')
    marker = saved.with_suffix(saved.suffix + '.installed.json')
    hashes = json.loads(marker.read_text(encoding='utf-8'))['hashes'] if marker.is_file() else []
    if digest(live) not in [digest(saved), *hashes]:
        raise ValueError('Unrecognized live modification; refusing to overwrite it')
    running_check(); atomic_copy(saved, live); marker.unlink(missing_ok=True)
    return dict(original=str(saved), live=str(live))


def status(archive):
    import ac1_sp
    live, saved = paths(Path(archive).name); src = saved if saved.is_file() else live
    return dict(live=str(live), exists=True, original=digest(live)==digest(src), release=str(src),
                game=str(live.parent), exe=str(ac1_sp.executable()),
                from_release=Path(archive).resolve()==src.resolve(), game_key='AC1', readonly=not ac1_sp.experimental())
