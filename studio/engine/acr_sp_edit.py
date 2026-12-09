"""Experimental ACR SP native rigid-transform builder (no AC3 MP assumptions).

Only independent static top-level entities are editable. Same-cell copies/removals
are supported; merged physics, external asset placement, cell transfers and navmesh
edits require separate validation. Enabled by default; explicit Install and verified backups only.
"""
import collections
import hashlib
import json
import math
import os
import shutil
import struct
import tempfile
from pathlib import Path

import acrlib
from ac3editor import mapdata as M
from ac3editor.workspace import WORK
from datafile import compress, decompress
from forge import Forge
from forge_write import ArchiveImage, set_payload, write
from mapwalk import split_prefix, first_chunk, walk, rebuild, object_bytes, NO_FILTER
from transplant import object_at

MANIFEST = 'acr-sp-build.json'
TEST_MODE = 'REFORGED_ACR_EXPERIMENTAL'
MAX_MOVE = 1.0


def experimental():
    return os.environ.get(TEST_MODE, '1') != '0'


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def inside(path, folder):
    try:
        return Path(folder).resolve() in Path(path).resolve().parents
    except (OSError, ValueError):
        return False


def schema_for(exe=None):
    if exe is None:
        root = acrlib.root()
        if not root:
            raise FileNotFoundError('Configure Revelations SP in File > Settings')
        exe = Path(root) / acrlib.EXE
    return M.use_schema_of(os.fspath(exe))


def cell_record(name):
    return (len(name) == 19 and name.startswith('Cell') and
            name[4:9].isdigit() and name.endswith('_DataBlock'))


def null_ptr(v):
    return isinstance(v, M.Ptr) and v.status == 3


def members_of(schema, ent):
    """Read MultiMeshShape handles on top-level and inline entity groups."""
    for comp in ent.fields.get('Components', []):
        comp = M._obj(comp)
        if comp is None or schema.name_of(comp.type_hash) != 'MultiInertComponent':
            continue
        sh = M._obj(comp.fields.get('Shape'))
        if sh is None or schema.name_of(sh.type_hash) != 'MultiMeshShape':
            raise ValueError('Unknown MultiInertComponent.Shape layout')
        handles = sh.fields['ContainedEntities']
        if len(handles) != len(sh.fields['ContainedShapes']):
            raise ValueError('Merged member/shape count mismatch')
        for handle in handles:
            yield handle.id
    for child in ent.fields.get('Entities', []):
        child = M._obj(child)
        if child is not None:
            yield from members_of(schema, child)


def eligibility(schema, ent, rec, merged, local_shapes):
    """Return a reason, or None for a simple independently positioned object."""
    if schema.name_of(ent.type_hash) != 'Entity' or not cell_record(rec):
        return 'not a top-level Entity in a cell'
    if ent.id in merged:
        return 'merged collision member'
    f = ent.fields
    if f.get('IsStatic') != b'\x01' or f.get('FakeCellIndex') != b'\xff\xff':
        return 'dynamic or fake-cell object'
    if not null_ptr(f.get('Hierarchy')):
        return 'non-null hierarchy'
    cs = [M._obj(c) for c in f.get('Components', [])]
    if any(c is None for c in cs):
        return 'non-inline component'
    names = sorted(schema.name_of(c.type_hash) for c in cs)
    if names not in (['Visual'], ['InertComponent', 'Visual']):
        return 'unsupported components: ' + ', '.join(names)
    if names == ['InertComponent', 'Visual']:
        c = next(c for c in cs if schema.name_of(c.type_hash) == 'InertComponent')
        if c.fields.get('IsMerged') != b'\x00':
            return 'merged InertComponent'
        # The ACR InertComponent can own a GuidanceSystem through a pointer.
        # No non-null pointer is accepted by the translation-only prototype.
        if any(isinstance(v, M.Ptr) and not null_ptr(v) for v in c.fields.values()):
            return 'linked physics or guidance data'
        rb = M._obj(c.fields.get('RigidBody'))
        if rb is None or M._link(rb.fields.get('Shape')) not in local_shapes:
            return 'collision shape not defined in this archive'
        mats = [v for v in rb.fields.values() if isinstance(v, bytes) and len(v) == 64]
        identity = struct.pack('<16f', 1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1)
        if len(mats) != 1 or any(abs(a-b) > 1e-5 for a,b in zip(struct.unpack('<16f', mats[0]), struct.unpack('<16f', identity))):
            return 'non-identity rigid body transform'
    if len(f.get('GlobalMatrix', b'')) != 64:
        return 'missing matrix'
    return None


def survey(archive, schema, full=False):
    """Count records/classes, round-trip key objects, and classify translations.

    `full=True` also checks renderable resources. An unreadable entity/merged
    carrier makes editing fail closed, but never changes the source file.
    """
    C = M.Codec(schema)
    critical = {'Entity','EntityGroup','MeshShape','GridCellDataBlock'}
    selected = critical | ({'Mesh','Material','LODSelector','TextureSet','CollisionMaterial'} if full else set())
    counts, exact, errors = collections.Counter(), collections.Counter(), collections.Counter()
    roots, merged, shapes, ambiguous, inline_ids = {}, set(), set(), set(), set()
    record_count = linked = object_count = 0
    with Forge(os.fspath(archive)) as f:
        if f.version != 25:
            raise ValueError(f'Unsupported FORGE version {f.version}')
        for rec in f.records:
            if rec.name == 'GlobalMetaFile' or rec.size <= 8:
                continue
            pairs, payload = split_prefix(f.read(rec))
            plain = decompress(payload)
            rows, table = walk(plain)
            record_count += 1
            linked += bool(pairs)
            object_count += len(rows)
            for off, size, serial, filt in rows:
                obj = object_at(plain, off, size)
                cn = schema.name_of(obj['type'])
                counts[cn] += 1
                if cn not in selected:
                    continue
                try:
                    root = C.decode(obj['body'])
                    if root.obj.type_hash != obj['type'] or C.encode(root) != obj['body']:
                        raise ValueError('not byte-exact')
                    exact[cn] += 1
                    ent = root.obj
                    if cn == 'MeshShape':
                        shapes.add(ent.id)
                    elif cn in ('Entity','EntityGroup'):
                        merged.update(members_of(schema, ent))
                        pending = list(ent.fields.get('Entities', []))
                        while pending:
                            child = M._obj(pending.pop())
                            if child is not None:
                                inline_ids.add(child.id)
                                pending.extend(child.fields.get('Entities', []))
                        if cn == 'Entity':
                            if ent.id in roots:
                                ambiguous.add(ent.id)
                            roots[ent.id] = (rec.index, rec.name, obj['name'], ent)
                except Exception as e:
                    errors[cn] += 1
    allowed, denied = {}, collections.Counter()
    safe = not any(errors[c] for c in critical)
    for uid, (idx, rec, name, ent) in roots.items():
        why = 'ambiguous uid' if uid in ambiguous or uid in inline_ids else eligibility(schema, ent, rec, merged, shapes)
        if why is None and any(token in name.lower() for token in ('ground', 'terrain', 'door', 'apple', 'placeholder')):
            why = 'world or potentially scripted object'
        if why is None and safe:
            allowed[uid] = (idx, rec, name, ent.fields['GlobalMatrix'])
        else:
            denied[why or 'incomplete critical decode'] += 1
    return dict(records=record_count, linked=linked, objects=object_count,
                counts=dict(counts), exact=dict(exact), errors=dict(errors), merged=len(merged),
                allowed=allowed, denied=dict(denied), safe=safe)


def reframe(raw, plain):
    pairs, _ = split_prefix(raw)
    p = 4 + 8 * len(pairs)
    walk(plain)
    result = raw[:p] + compress(plain, first_chunk=first_chunk(plain), pack=True)[4:]
    pairs2, payload2 = split_prefix(result)
    if pairs2 != pairs or decompress(payload2) != plain:
        raise ValueError('Record round-trip failed')
    return result


def new_matrix(old, matrix, allow_same=False):
    import numpy as np
    a = np.frombuffer(old, '<f4').astype(np.float64).reshape(4,4)
    b = np.asarray(matrix, dtype=np.float64)
    if b.shape != (16,) or not np.isfinite(b).all() or not np.isfinite(a).all():
        raise ValueError('Invalid matrix')
    b = b.reshape(4,4)
    if not np.allclose(a[:,3], (0,0,0,1), atol=1e-5) or not np.allclose(b[:,3], a[:,3], atol=1e-5):
        raise ValueError('Expected an affine transform')
    if np.linalg.norm(b[3,:3]-a[3,:3]) > MAX_MOVE + 1e-6:
        raise ValueError('Translation is limited to one metre until cell relocation is implemented')
    rel = np.linalg.solve(a[:3,:3], b[:3,:3])
    if not np.allclose(rel @ rel.T, np.eye(3), atol=1e-5) or abs(np.linalg.det(rel)-1)>1e-5:
        raise ValueError('Only rigid rotation/translation is supported, not scaling or reflection')
    b[:,3] = a[:,3]
    result = b.astype('<f4').tobytes()
    if result == old and not allow_same:
        raise ValueError('Transform is too small to serialize')
    return result


def edit_plain(plain, changes, codec, schema):
    rows, table = walk(plain)
    out, seen = [], set()
    for off, size, serial, filt in rows:
        obj = object_at(plain, off, size)
        body = obj['body']
        uid = body[2:6] if body[:2] == M.UID_MARK else None
        if uid in changes and schema.name_of(obj['type']) == 'Entity':
            if uid in seen:
                raise ValueError('Duplicate entity UID')
            root = codec.decode(body)
            old = root.obj.fields['GlobalMatrix']
            new = changes[uid]
            if codec.encode(root) != body or body.count(old) != 1:
                raise ValueError('Entity is not uniquely byte-exact')
            root.obj.fields['GlobalMatrix'] = new
            encoded = codec.encode(root)
            if encoded != body.replace(old, new, 1) or codec.decode(encoded).obj.fields['GlobalMatrix'] != new:
                raise ValueError('Unexpected change outside GlobalMatrix')
            raw_obj = object_bytes(obj, encoded)
            seen.add(uid)
        else:
            raw_obj = plain[off:off+size]
        out.append((serial, raw_obj, None if filt == NO_FILTER else filt))
    if seen != set(changes):
        raise ValueError('Not all edits were found in their original records')
    return rebuild(out, table)


def verify_records(src, dest, expected):
    with Forge(os.fspath(src)) as a, Forge(os.fspath(dest)) as b:
        if a.version != b.version or len(a.records) != len(b.records):
            raise ValueError('Archive structure changed')
        for ra, rb in zip(a.records, b.records):
            if (ra.index, ra.name, ra.uid, ra.next_index, ra.prev_index) != (rb.index, rb.name, rb.uid, rb.next_index, rb.prev_index):
                raise ValueError('Archive record identity changed')
            if b.read(rb) != (expected[ra.index] if ra.index in expected else a.read(ra)):
                raise ValueError(f'Unexpected payload change in {rb.name}')
    return len(a.records)


def translate_archive(src, dest, moves, schema, log=print, census=None, copies=(), removes=(), shared=(), result=None, places=(), aliases=()):
    """Write verified static rigid transforms and same-cell copies/removals."""
    import acr_topology as T
    src,dest=Path(src).resolve(),Path(dest).resolve();root=acrlib.root()
    if dest.exists() or dest==src or (root and inside(dest,root)):
        raise ValueError('Output must be new and outside the game installation')
    if not (moves or copies or removes or places):raise ValueError('No supported edits requested')
    before=digest(src)
    census=census or survey(src,schema)
    if not census['safe']:raise ValueError('Critical objects failed exact decoding; no build written')
    from native_placement import acr_grid, resolve_places, placement_matrix, native_keys
    cells=acr_grid(src,schema) if copies or places else {}
    copies=list(copies)
    if places:
        native_keys(places,src,aliases)
        # The ACR worker has already selected the ACR schema; direct callers must
        # use schema_for(exe) as well. Never switch the main AC3 worker's schema.
        if M.schema() is not schema:raise ValueError('ACR placement needs the active ACR schema')
        md=M.load(str(src),log=log)
        for spec in resolve_places(places,src,md,census['allowed'],cells,aliases):
            copies.append(dict(spec,_library_place=True))
    changes=collections.defaultdict(dict);by_copy=collections.defaultdict(list);remove_ids=set()
    for move in moves:
        uid=bytes.fromhex(move['uid'])
        if uid not in census['allowed']:raise ValueError(f"{move.get('name',move['uid'])}: not eligible for native transform")
        idx,rec,name,old=census['allowed'][uid]
        if uid in changes[idx]:raise ValueError('Duplicate edit UID')
        changes[idx][uid]=new_matrix(old,move['matrix'])
    for item in copies:
        if not isinstance(item,dict) or item.get('climb') or item.get('group') or item.get('path'):raise ValueError('Unsupported copy request')
        uid=bytes.fromhex(item['uid'])
        if uid not in census['allowed']:raise ValueError('Copy target is not an eligible static entity')
        by_copy[uid].append(item)
    for item in removes:
        if not isinstance(item,str):raise ValueError('Invalid removal request')
        uid=bytes.fromhex(item)
        if uid not in census['allowed'] or uid in remove_ids:raise ValueError('Removal target is not uniquely eligible')
        remove_ids.add(uid)
    if remove_ids & (set(by_copy)|{u for d in changes.values() for u in d}):raise ValueError('Conflicting edits')
    C=M.Codec(schema)
    fresh=T.prepare(src,tuple(Path(x).resolve() for x in shared),by_copy,remove_ids,C,schema,census['allowed']) if by_copy or remove_ids else iter(())
    copy_records=collections.defaultdict(dict);remove_records=collections.defaultdict(set)
    for u,specs in by_copy.items():copy_records[census['allowed'][u][0]][u]=specs
    for u in remove_ids:remove_records[census['allowed'][u][0]].add(u)
    affected=set(changes)|set(copy_records)|set(remove_records)
    image=ArchiveImage.read(os.fspath(src));expected={};created=[];placed=[]
    with Forge(os.fspath(src)) as f:
        for rec in f.records:
            if rec.index not in affected:continue
            raw=f.read(rec);plain=decompress(split_prefix(raw)[1])
            if rec.index in copy_records or rec.index in remove_records:
                def copy_matrix(old, matrix, allow_same=False):
                    import numpy as np
                    return placement_matrix(np.frombuffer(old,'<f4'),matrix,cells.get(rec.name)).tobytes()
                updated,new=T.edit_cell(plain,changes[rec.index],copy_records[rec.index],remove_records[rec.index],C,schema,fresh,copy_matrix,placed=placed)
                created.extend(new)
            else:updated=edit_plain(plain,changes[rec.index],C,schema)
            expected[rec.index]=reframe(raw,updated);set_payload(image,rec.index,expected[rec.index])
    if digest(src)!=before:raise ValueError('Source changed during build')
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        candidate=Path(tmp)/dest.name;write(os.fspath(candidate),image)
        count=verify_records(src,candidate,expected)
        readback=survey(candidate,schema)
        if not readback['safe']:raise ValueError('Build failed critical object decoding')
        for rows in changes.values():
            for uid,mat in rows.items():
                if uid not in readback['allowed'] or readback['allowed'][uid][3]!=mat:raise ValueError('Read-back matrix differs')
        if any(bytes.fromhex(u) not in readback['allowed'] for u in created) or any(u in readback['allowed'] for u in remove_ids):
            raise ValueError('Copy/removal failed readback')
        if digest(src)!=before:raise ValueError('Source changed during build verification')
        with candidate.open('rb') as a,dest.open('xb') as b:shutil.copyfileobj(a,b)
    if result is not None:result.update(created=created,removed=len(remove_ids),placed=placed)
    log(f'ACR SP: {len(moves)} transforms, {len(created)} copies, {len(remove_ids)} removals; {count} payloads verified')
    return count,len(expected)


def backup(name):
    return Path(WORK) / 'originals' / 'ACR' / name


def live_path(name):
    root = acrlib.root()
    if not root or Path(name).name != name or not acrlib.WORLD.fullmatch(name) or name.endswith('_dlc.forge'):
        raise ValueError('Not a configured ACR SP world')
    p = Path(root) / name
    if not p.is_file():
        raise FileNotFoundError(p)
    if p.resolve().parent != Path(root).resolve():
        raise ValueError('Live path is outside the ACR SP root')
    return p


def original_path(archive):
    live = live_path(Path(archive).name)
    saved = backup(live.name)
    return saved if saved.is_file() else live


def build_request(req, schema, log=print):
    if not experimental():
        raise RuntimeError('Experimental ACR SP builds are disabled')
    unsupported = ('regions','sculpts','routes','nav_areas','climbable',
                   'climbable_outside','spawns','map_settings','boundaries','groups')
    if any(req.get(k) for k in unsupported):
        raise ValueError('Unsupported edit: ACR supports native static move/rotate/copy/remove/stock placement only')
    src = original_path(req['archive'])
    requested = Path(req['archive']).resolve()
    if requested != src.resolve():
        if requested != live_path(src.name).resolve() or digest(requested) != digest(src):
            raise ValueError('Open the original archive before building')
    if any(m.get('building') for m in req.get('moves', [])):
        raise ValueError('Grouped building moves are not supported by this prototype')
    root = Path(WORK) / 'builds' / 'ACR' / 'SP'
    root.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=src.stem + '_', dir=root))
    dest = out / src.name
    before=digest(src);details={}
    shared=[p for p in Path(acrlib.root()).glob('DataPC*.forge') if p.name.lower() in {'datapc.forge','datapc_extra.forge'}]
    if (req.get('copies') or req.get('removes') or req.get('places')) and not (Path(acrlib.root())/'DataPC.forge').is_file():
        raise ValueError('DataPC.forge is required for UID/reference census')
    try:
        count,changed=translate_archive(src,dest,req.get('moves') or [],schema,log=log,copies=req.get('copies') or [],removes=req.get('removes') or [],shared=shared,result=details,places=req.get('places') or [],aliases=(requested,))
        if digest(src)!=before:raise ValueError('Source changed during build')
    except BaseException:
        shutil.rmtree(out,ignore_errors=True);raise
    manifest = dict(game='ACR', edition='SP', name=src.name, verified=True,
                    source_sha256=before, build_sha256=digest(dest))
    (out / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return dict(dest=os.fspath(dest), verified=True, runtime_verified=False, created=details['created'], placed=details['placed'], added=details['created'], plugs=[],
                report=[f'{len(req.get("moves",[]))} transforms, {len(details["created"])} copies, {details["removed"]} removals in {changed} record(s)'],
                checks=[f'{count} record payloads verified; changed matrices read back'],
                warnings=['Experimental ACR SP build: no in-game validation or cell relocation; use only for testing.'])


def atomic_copy(src, dest):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=dest.name+'.', suffix='.part', dir=dest.parent)
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        if digest(src) != digest(tmp):
            raise IOError('Copy verification failed')
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def running_check():
    import subprocess
    if os.name == "nt":
        proc = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
        running = b"acrsp.exe" in proc.stdout.lower()
    else:
        running = False
    if running:
        raise RuntimeError('Close ACRSP.exe before changing live files')


def marker_hashes(marker):
    if not marker.is_file():
        return []
    data = json.loads(marker.read_text(encoding='utf-8'))
    return list(data.get('hashes') or ([data['hash']] if 'hash' in data else []))


def write_marker(marker, hashes):
    fd, tmp = tempfile.mkstemp(prefix=marker.name+'.', suffix='.part', dir=marker.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump({'hashes': list(dict.fromkeys(hashes))}, f)
        os.replace(tmp, marker)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def install_build(dest, log=print):
    if not experimental():
        raise RuntimeError('Experimental ACR SP install is disabled')
    running_check()
    dest = Path(dest).resolve()
    if not inside(dest, Path(WORK) / 'builds' / 'ACR' / 'SP'):
        raise ValueError('Not an ACR SP workspace build')
    manifest = json.loads((dest.parent / MANIFEST).read_text(encoding='utf-8'))
    if (manifest.get('game'),manifest.get('edition'),manifest.get('name'),manifest.get('verified')) != ('ACR','SP',dest.name,True) or digest(dest) != manifest.get('build_sha256'):
        raise ValueError('Build manifest or hash mismatch')
    live = live_path(dest.name)
    saved = backup(dest.name)
    if not saved.exists():
        if digest(live) != manifest['source_sha256']:
            raise ValueError('Live source changed since build')
        atomic_copy(live, saved)
    if digest(saved) != manifest['source_sha256']:
        raise ValueError('Build source differs from the kept original')
    live_hash = digest(live)
    marker = saved.with_suffix(saved.suffix + '.installed.json')
    previous = marker_hashes(marker)
    if live_hash not in [manifest['source_sha256'], *previous]:
        raise ValueError('Unrecognized live modification; refusing to overwrite it')
    # Record the expected hash before replacing the live file, so recovery is
    # possible even if the application is interrupted immediately afterwards.
    write_marker(marker, [*previous, live_hash, manifest['build_sha256']])
    running_check()
    atomic_copy(dest, live)
    write_marker(marker, [manifest['build_sha256']])
    log(f'ACR SP: installed experimental build, original kept at {saved}')
    return dict(live=os.fspath(live))


def restore_original(archive):
    running_check()
    live = live_path(Path(archive).name)
    saved = backup(live.name)
    if not saved.is_file():
        raise FileNotFoundError('No ACR SP original backup')
    marker = saved.with_suffix(saved.suffix + '.installed.json')
    previous = marker_hashes(marker)
    if digest(live) not in [digest(saved), *previous]:
        raise ValueError('Unrecognized live modification; refusing to overwrite it')
    running_check()
    atomic_copy(saved, live)
    marker.unlink(missing_ok=True)
    return dict(original=os.fspath(saved), live=os.fspath(live))


def status(archive):
    live = live_path(Path(archive).name)
    src = original_path(archive)
    return dict(live=os.fspath(live), exists=True, original=(digest(live) == digest(src)),
                release=os.fspath(src), game=os.fspath(live.parent), exe=os.fspath(live.parent/acrlib.EXE),
                from_release=Path(archive).resolve() == src.resolve(), readonly=not experimental(), game_key='ACR')
