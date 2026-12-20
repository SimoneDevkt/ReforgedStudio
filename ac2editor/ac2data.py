"""Reading an Assassin's Creed II world archive (.forge v25) into ac3editor.mapdata.MapData for the Studio viewport.

Read-only, written cleanly on top of forgelib (forge.Forge + datafile.decompress) using Scimitar CRC32 type hashes.
Handles:
* AC2 record framing: leading external-link table (u32 n + n * 8 bytes), standard and alternate/HD-repacked LZO2A
  chunk headers, optional trailing AnvilToolkit LZMA stamp.
* Entity and EntityGroup (including inline child entities): GlobalMatrix, Visual (Mesh or LODSelector -> LOD0 Mesh),
  InertComponent -> RigidBody -> MeshShape, component labels.
* Mesh: VertexFormat 0 (stride 32, skinned), 3 (stride 24), 4 (stride 20); 16/32-bit index buffer; StandardPrimitives
  (triangle lists); per-submesh Material mapping from MeshInstancingData.
* Material -> TextureSet -> TextureMap (DXT1/DXT3/DXT5 extracted once as DDS into <workspace>/cache/textures/).
* MeshShape: Vertices, IndicesTriangles, CollisionFilterInfo.Layer, and CollisionMaterial names.
* GuidanceSystem: climb edges (GuidanceObject + CompressPoints) for the viewport's Climbing overlay.
"""
import os
import re
import pickle
import struct
import sys
import time
import zlib

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
FORGE_REPO = os.environ.get("AC3_FORGE") or os.path.join(REPO, "forgelib")
for _p in (REPO, FORGE_REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import datafile  # noqa: E402
from forge import Forge  # noqa: E402
from ac3editor import realtree  # noqa: E402
from ac3editor.mapdata import CACHE, Entity, MapData, UID_MARK  # noqa: E402
from ac3editor.scenebuild import NOT_CLIMBABLE  # noqa: E402
from ac3editor.workspace import WORK  # noqa: E402

AC2_CACHE_VERSION = 10             # (9: AC2 VertexFormat 0 scale 16/32767; 10: RealTreeMesh trees)

# Scimitar engine class hashes: CRC32 of the class name.
def _h(name):
    return zlib.crc32(name.encode("latin-1"))


T_ENTITY = _h("Entity")
T_ENTITY_GROUP = _h("EntityGroup")
T_VISUAL = _h("Visual")
T_MESH = _h("Mesh")
T_REAL_TREE = _h("RealTreeMesh")
T_LOD_SELECTOR = _h("LODSelector")
T_LOD_DESCRIPTOR = _h("LODDescriptor")
T_MESH_DATA = _h("MeshData")
T_MESH_PRIMITIVE = _h("MeshPrimitive")
T_MESH_INSTANCING = _h("MeshInstancingData")
T_MESH_SHAPE = _h("MeshShape")
T_MATERIAL = _h("Material")
T_TEXTURE_SET = _h("TextureSet")
T_TEXTURE_MAP = _h("TextureMap")
T_COMPILED_TEX = _h("CompiledTextureMap")
T_INERT = _h("InertComponent")
T_RIGID_BODY = _h("RigidBody")
T_CFI = _h("CollisionFilterInfo")
T_COL_MAT = _h("CollisionMaterial")
T_GUIDANCE = _h("GuidanceSystem")
T_GUIDANCE_OBJ = _h("GuidanceObject")
T_EDGE_FILTER = _h("EdgeFilter")
T_BOUNDING_VOL = _h("BoundingVolume")
T_ENTITY_DESC = _h("EntityDescriptor")
T_DATA_LAYER = _h("DataLayerFilter")

B_ENTITY = struct.pack("<I", T_ENTITY)
B_VISUAL = struct.pack("<I", T_VISUAL)
T_SKELETON = _h("Skeleton")
B_SKELETON_COMP = struct.pack("<I", _h("SkeletonComponent"))
B_MESH_BONE = struct.pack("<I", _h("MeshBone"))


def _skeleton_of(buf):
    """An entity's SkeletonComponent's Skeleton (the Visual's layout: Active at +4, a link flag at +5, the id at +7)."""
    k = buf.find(B_SKELETON_COMP)
    if k < 0 or k + 11 > len(buf) or buf[k + 5] != 1:
        return None
    oid = struct.unpack_from("<I", buf, k + 7)[0]
    return _uid_bytes(oid) if oid else None
B_INERT = struct.pack("<I", T_INERT)
B_RIGID_BODY = struct.pack("<I", T_RIGID_BODY)
B_GUIDANCE = struct.pack("<I", T_GUIDANCE)
B_OUT_OF_BOUNDS = struct.pack("<I", _h("OutOfBoundsComponent"))
B_LARGE_MESH_CHUNK = struct.pack("<I", 0x132FE22D)         # LargeMeshChunkComponent
B_GUIDANCE_OBJ = struct.pack("<I", T_GUIDANCE_OBJ)
B_EDGE_FILTER = struct.pack("<I", T_EDGE_FILTER)
B_BOUNDING_VOL = struct.pack("<I", T_BOUNDING_VOL)
B_ENTITY_DESC = struct.pack("<I", T_ENTITY_DESC)
B_DATA_LAYER = struct.pack("<I", T_DATA_LAYER)
B_LOD_DESC = struct.pack("<I", T_LOD_DESCRIPTOR)
B_MESH_DATA = struct.pack("<I", T_MESH_DATA)
B_MESH_INST = struct.pack("<I", T_MESH_INSTANCING)
B_CFI = struct.pack("<I", T_CFI)
B_COMPILED_TEX = struct.pack("<I", T_COMPILED_TEX)

STD_MAGIC = struct.pack("<II", datafile.MAGIC, datafile.VERSION)
VALID_CHUNK_META = (
    b"\x01\x00\x02\x00\x80\x00\x80",  # LZO2A
    b"\x01\x00\x00\x00\x80\x00\x80",  # LZO1X
    b"\x01\x00\x01\x00\x80\x00\x80",  # LZO1X alt
)
DDS_FOURCC = {2: b"DXT1", 3: b"DXT1", 4: b"DXT3", 5: b"DXT5"}

KNOWN_CLASS_NAMES = {
    T_ENTITY: "Entity",
    T_ENTITY_GROUP: "EntityGroup",
    T_MESH: "Mesh",
    T_REAL_TREE: "RealTreeMesh",
    T_LOD_SELECTOR: "LODSelector",
    T_MESH_SHAPE: "MeshShape",
    T_MATERIAL: "Material",
    T_TEXTURE_SET: "TextureSet",
    T_TEXTURE_MAP: "TextureMap",
    T_COL_MAT: "CollisionMaterial",
}

_DETECT_CACHE = {}
_QUADTREE_CACHE = {}
_CLIMB_CACHE = {}


def decompress_record(raw):
    """Decompress an AC2 forge record payload -> (raw_bytes, first_chunk_size) or (None, 0).

    Handles the AC2 leading external-link table (u32 n + n * 8 bytes), both standard and alternate chunk magic
    headers (found on World / HD-repacked records), and ignores trailing AnvilToolkit LZMA stamps.
    """
    if len(raw) < 21:
        return None, 0
    n_links = struct.unpack_from("<I", raw, 0)[0]
    if n_links > 100000:
        return None, 0
    pos = 4 + 8 * n_links
    if pos + 17 > len(raw):
        return None, 0
    chunks = []
    for _ in range(2):
        if pos + 17 > len(raw):
            break
        if raw[pos + 8:pos + 15] not in VALID_CHUNK_META and raw[pos:pos + 8] != STD_MAGIC:
            return None, 0
        cnt = struct.unpack_from("<H", raw, pos + 15)[0]
        header_end = pos + 17 + 4 * cnt
        if cnt == 0 or header_end > len(raw):
            return None, 0
        body_len = 0
        for i in range(cnt):
            _raw_sz, comp_sz = struct.unpack_from("<HH", raw, pos + 17 + 4 * i)
            body_len += 4 + comp_sz
        end = header_end + body_len
        if end > len(raw):
            return None, 0
        chunks.append(STD_MAGIC + raw[pos + 8:end])
        pos = end
    if not chunks:
        return None, 0
    try:
        packed = b"\x00\x00\x00\x00" + b"".join(chunks)
        data = datafile.decompress(packed)
        first = datafile.first_chunk_raw_size(b"\x00\x00\x00\x00" + chunks[0])
        return data, first
    except Exception:  # noqa: BLE001
        return None, 0


def _clean_name(raw_bytes, kind, oid):
    if raw_bytes and all(32 <= b <= 126 for b in raw_bytes):
        return raw_bytes.decode("ascii")
    cls = KNOWN_CLASS_NAMES.get(kind, f"Obj_{kind:08X}")
    return f"{cls}_{oid:08X}"


def walk_record(data, first):
    """Yield (oid_u32, name, type_hash, body_bytes) for every object in a decompressed AC2 record."""
    if first < 2 or first > len(data):
        return
    count = struct.unpack_from("<H", data, 0)[0]
    pos = first
    for i in range(count):
        if 2 + 10 * (i + 1) > first:
            break
        oid, sz, _flags = struct.unpack_from("<IIH", data, 2 + 10 * i)
        if sz < 12 or pos + sz > len(data):
            break
        kind, _bsz, nlen = struct.unpack_from("<III", data, pos)
        if 12 + nlen > sz:
            pos += sz
            continue
        name = _clean_name(data[pos + 12:pos + 12 + nlen], kind, oid)
        body = data[pos + 12 + nlen:pos + sz]
        yield oid, name, kind, body
        pos += sz


def detect_layout(path):
    """Detect native Scimitar v25 SP layout: 'ac2', 'acb_sp', 'acr_sp' (Revelations), or None (cached by path/size/mtime)."""
    if not path or not os.path.isfile(path):
        return None
    ap = os.path.abspath(path)
    try:
        st = os.stat(ap)
    except OSError:
        return None
    key = (os.path.normcase(ap), st.st_size, int(st.st_mtime))
    if key in _DETECT_CACHE:
        return _DETECT_CACHE[key]
    res = _detect_layout_uncached(ap)
    _DETECT_CACHE[key] = res
    return res


def _detect_layout_uncached(ap):
    nc = os.path.normcase(ap)
    try:
        import acrlib
        if acrlib.is_acr(ap):
            return "acr_sp"
    except Exception:  # noqa: BLE001 - no Revelations here
        pass
    for game, lay in (("AC2", "ac2"), ("ACB", "acb_sp")):
        orig_dir = os.path.normcase(os.path.join(WORK, "originals", game))
        if nc.startswith(orig_dir + os.sep):
            return lay
        try:
            from ac3editor import games
            inst = games.profile(game, "SP").install()
            if inst.get("found") and inst.get("mp_dir"):
                gdir = os.path.normcase(os.path.abspath(inst["mp_dir"]))
                # Match files directly inside the SP root (not inside a `multi\` subfolder!)
                if os.path.normcase(os.path.dirname(ap)) == gdir:
                    return lay
        except Exception:  # noqa: BLE001
            pass

    # AC3 multiplayer archives share the v25 texture layout with ACB SP, so the sniff below would misread them.
    # Converted multiplayer maps keep their original prefix, including inside AC3MP_Mods.
    if os.path.basename(nc).lower().startswith(("datapc_ac3mp_", "datapc_acga_", "datapc_ac2mp_", "datapc_acfe_")):
        return None

    # Binary sniff: inspect TextureMap (CompiledTextureMap@78 => AC2; @82 + 61B footer => ACB SP)
    # and Entity matrix offset (fields+0 => AC2; fields+1 => ACB SP).
    try:
        with Forge(ap) as f:
            if f.version != 25:
                return None
            checked = 0
            for rec in f.records:
                if rec.name == "GlobalMetaFile":
                    continue
                if "Diffuse" in rec.name or "Normal" in rec.name or "Map" in rec.name or checked < 40:
                    d, first = decompress_record(f.read(rec))
                    if d is None:
                        continue
                    checked += 1
                    for _oid, _name, kind, body in walk_record(d, first):
                        if kind == T_TEXTURE_MAP and len(body) >= 90:
                            if body[78:82] == B_COMPILED_TEX:
                                return "ac2"
                            if body[82:86] == B_COMPILED_TEX:
                                dlen = struct.unpack_from("<I", body, 86)[0]
                                if len(body) - (90 + dlen) == 61:
                                    return "acb_sp"
                    if checked >= 60:
                        break
    except Exception:  # noqa: BLE001
        return None
    return None


def is_ac2_archive(path):
    """True when `path` is an Assassin's Creed II .forge archive."""
    return detect_layout(path) == "ac2"


def is_acb_sp_archive(path):
    """True when `path` is an Assassin's Creed Brotherhood SP .forge archive."""
    return detect_layout(path) == "acb_sp"


def quadtree_level0_cap(path):
    """Root quadtree cell index (340 for 16x16, 1364 for 32x32, 5460 for 64x64) holding far low-LOD Fake/LOD1
    stand-ins, so intermediate quadtree cells (which store large LOD0 ground chunks in open worlds like Rome) stay visible."""
    ap = os.path.abspath(path)
    try:
        st = os.stat(ap)
    except OSError:
        return 0
    key = (os.path.normcase(ap), st.st_size, int(st.st_mtime))
    if key in _QUADTREE_CACHE:
        return _QUADTREE_CACHE[key]
    cap = 0
    try:
        with Forge(ap) as f:
            max_c = -1
            for rec in f.records:
                rn = rec.name
                if len(rn) == 19 and rn.startswith("Cell") and rn.endswith("_DataBlock") and rn[4:9].isdigit():
                    c = int(rn[4:9])
                    if c > max_c:
                        max_c = c
            if max_c >= 256:
                for cols in (16, 32, 64, 128):
                    l0 = cols * cols
                    root_cell = (4 * l0 - 1) // 3 - 1
                    if max_c <= root_cell:
                        cap = root_cell if max_c == root_cell else 0
                        break
    except Exception:  # noqa: BLE001
        cap = 0
    _QUADTREE_CACHE[key] = cap
    return cap


def _uid_bytes(oid):
    return struct.pack("<I", oid)


def _plausible_matrix(m):
    if abs(m[3]) > 1e-3 or abs(m[7]) > 1e-3 or abs(m[11]) > 1e-3 or abs(m[15] - 1.0) > 1e-3:
        return False
    for r in range(3):
        n2 = m[4 * r] ** 2 + m[4 * r + 1] ** 2 + m[4 * r + 2] ** 2
        if not (1e-4 < n2 < 1e4):
            return False
    return all(abs(m[12 + k]) < 20000.0 for k in range(3))


def _parse_components(buf):
    """Extract (visual_uid_bytes_or_None, shape_uid_bytes_list, component_names) from an Entity's tail bytes."""
    comps = []
    visual = None
    shapes = []

    vp = buf.find(B_VISUAL)
    if vp >= 0:
        comps.append("Visual")
        if vp + 5 <= len(buf) and buf[vp + 4] == 0:
            comps.append("VisualOff")               # (its Active: not drawn, at least at first)
        if vp + 11 <= len(buf) and buf[vp + 5] == 1:
            oid = struct.unpack_from("<I", buf, vp + 7)[0]
            if oid:
                visual = _uid_bytes(oid)

    if buf.find(B_INERT) >= 0:
        comps.append("InertComponent")
    rp = buf.find(B_RIGID_BODY)
    while rp >= 0:
        if rp + 26 <= len(buf) and buf[rp + 20] == 1:
            sid = struct.unpack_from("<I", buf, rp + 22)[0]
            if sid:
                sb = _uid_bytes(sid)
                if sb not in shapes:
                    shapes.append(sb)
        rp = buf.find(B_RIGID_BODY, rp + 4)

    if buf.find(B_GUIDANCE) >= 0:
        comps.append("GuidanceSystem")
    if buf.find(B_OUT_OF_BOUNDS) >= 0:
        comps.append("OutOfBoundsComponent")
    cp = buf.find(B_LARGE_MESH_CHUNK)
    if cp >= 0 and cp + 14 <= len(buf):
        # A chunk of the map merged into one mesh; with finer ones (their number at +10), the game draws it only from
        # afar, in their place (LargeMeshComponent::UpdateVisibility, 015ae0f0 in AC2)
        comps.append("LargeMeshChunk (coarse)" if struct.unpack_from("<I", buf, cp + 10)[0] else "LargeMeshChunk")
    if buf.find(B_BOUNDING_VOL) >= 0:
        comps.append("BoundingVolume")
    if buf.find(B_ENTITY_DESC) >= 0:
        comps.append("EntityDescriptor")
    if buf.find(B_DATA_LAYER) >= 0:
        comps.append("DataLayerFilter")
    return visual, shapes, comps


def _other_visuals(buf):
    """What the Visual components after the first name, those switched on: an entity may have several - a tree its
    foliage (a RealTreeMesh, not read) and its trunk, a fountain its jet and its basin, a garden its beds."""
    out = []
    vp = buf.find(B_VISUAL)
    vp = buf.find(B_VISUAL, vp + 4) if vp >= 0 else -1
    while vp >= 0:
        if vp + 11 <= len(buf) and buf[vp + 4] != 0 and buf[vp + 5] == 1:
            oid = struct.unpack_from("<I", buf, vp + 7)[0]
            if oid and _uid_bytes(oid) not in out:
                out.append(_uid_bytes(oid))
        vp = buf.find(B_VISUAL, vp + 4)
    return out


def _parse_entity(oid, name, body, rec_name, group=None, mat_off=10):
    if len(body) < mat_off + 64 or body[:2] != UID_MARK:
        return None
    m = struct.unpack_from("<16f", body, mat_off)
    if not _plausible_matrix(m):
        return None
    visual, shapes, comps = _parse_components(body[mat_off + 64:])
    return Entity(name, _uid_bytes(oid), m, None, visual, shapes, comps, group=group, record=rec_name, layer=None,
                  more=_other_visuals(body[mat_off + 64:]), skeleton=_skeleton_of(body[mat_off + 64:]))


def _parse_entity_group(oid, name, body, rec_name, mat_off=10):
    """Decode an EntityGroup head and any inline child Entities embedded inside it."""
    out = []
    if len(body) < mat_off + 64 or body[:2] != UID_MARK:
        return out
    m = struct.unpack_from("<16f", body, mat_off)
    if not _plausible_matrix(m):
        return out

    # Locate inline Entity objects: `00 01 <oid:4> <T_ENTITY:4>` (+ 1 leading byte on ACB SP) followed by a plausible 4x4 matrix.
    delta = mat_off - 10
    starts = []
    pos = mat_off + 64
    while True:
        k = body.find(B_ENTITY, pos)
        if k < 0:
            break
        if k >= 6 and body[k - 6:k - 4] == UID_MARK and k + 68 + delta <= len(body):
            cm = struct.unpack_from("<16f", body, k + 4 + delta)
            if _plausible_matrix(cm):
                c_oid = struct.unpack_from("<I", body, k - 4)[0]
                starts.append((k - 6, c_oid, cm))
                pos = k + 68 + delta
                continue
        pos = k + 4

    head_end = starts[0][0] if starts else len(body)
    h_vis, h_shapes, h_comps = _parse_components(body[mat_off + 64:head_end])
    out.append(Entity(name, _uid_bytes(oid), m, None, h_vis, h_shapes, h_comps, group=None, record=rec_name, layer=None,
                      more=_other_visuals(body[mat_off + 64:head_end]), skeleton=_skeleton_of(body[mat_off + 64:head_end])))

    for idx, (s_off, c_oid, cm) in enumerate(starts):
        e_off = starts[idx + 1][0] if idx + 1 < len(starts) else len(body)
        c_vis, c_shapes, c_comps = _parse_components(body[s_off + mat_off + 64:e_off])
        out.append(Entity(f"{name}/{idx}", _uid_bytes(c_oid), cm, None, c_vis, c_shapes, c_comps,
                          group=name, record=rec_name, layer=None,
                          more=_other_visuals(body[s_off + mat_off + 64:e_off]),
                          skeleton=_skeleton_of(body[s_off + mat_off + 64:e_off])))
    return out


def _parse_lod_selector(body):
    """Extract LOD0 (first non-null LODDescriptor target) uid bytes from an AC2 LODSelector body."""
    pos = 0
    while True:
        k = body.find(B_LOD_DESC, pos)
        if k < 0 or k + 10 > len(body):
            return None
        if body[k + 4] == 1:
            oid = struct.unpack_from("<I", body, k + 6)[0]
            if oid:
                return _uid_bytes(oid)
        pos = k + 4


def _parse_material(body):
    """Extract TextureSet uid bytes from an AC2 Material body."""
    if len(body) < 17:
        return None
    p = 10
    if body[p] == 1:
        p += 6
    elif body[p] == 3:
        p += 5
    else:
        return None
    if p + 6 <= len(body) and body[p] == 1:
        ts_id = struct.unpack_from("<I", body, p + 2)[0]
        if ts_id:
            return _uid_bytes(ts_id)
    return None


def _parse_texture_set(body):
    """Extract list of TextureMap uid bytes from an AC2 TextureSet body."""
    out = []
    p = 10
    for _ in range(11):
        if p + 6 > len(body):
            break
        tag = body[p]
        if tag == 1:
            oid = struct.unpack_from("<I", body, p + 2)[0]
            if oid:
                out.append(_uid_bytes(oid))
            p += 6
        elif tag == 3:
            p += 6
        else:
            break
    return out


def _dds_bytes(body):
    """AC2 / ACB SP TextureMap body -> DDS file bytes, or None."""
    if len(body) < 86:
        return None
    if body[78:82] == B_COMPILED_TEX:
        ctm = 78
    elif len(body) >= 90 and body[82:86] == B_COMPILED_TEX:
        ctm = 82
    else:
        return None
    w, h = struct.unpack_from("<II", body, 10)
    fmt = struct.unpack_from("<I", body, 22)[0]
    mips = struct.unpack_from("<I", body, 34)[0]
    size = struct.unpack_from("<I", body, ctm + 4)[0]
    data_at = ctm + 8
    if fmt not in DDS_FOURCC or not (1 <= w <= 8192 and 1 <= h <= 8192) or data_at + size > len(body):
        return None
    fourcc = DDS_FOURCC[fmt]
    block = 8 if fourcc == b"DXT1" else 16
    linear = max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * block
    hdr = struct.pack("<4sIIIIIII44s", b"DDS ", 124,
                      0x1 | 0x2 | 0x4 | 0x1000 | 0x20000 | 0x80000,
                      h, w, linear, 0, max(mips, 1), bytes(44))
    pf = struct.pack("<II4sIIIII", 32, 0x4, fourcc, 0, 0, 0, 0, 0)
    caps = struct.pack("<IIIII", 0x1000 | (0x400008 if mips > 1 else 0), 0, 0, 0, 0)
    return hdr + pf + caps + body[data_at:data_at + size]


def _parse_mesh(body, skin_scale=10.0):
    """Decode AC2 Mesh -> (verts f32 (n,3), tris u32 (m,3), uv f32 (n,2), prim i32 (m,), mat_uids) or error str."""
    md = body.find(B_MESH_DATA)
    if md < 0 or md + 11 > len(body):
        return "no MeshData"
    is32 = body[md + 4]
    vfmt = body[md + 5]
    stride = body[md + 6]
    if stride < 8:
        return f"bad stride {stride}"
    c1 = struct.unpack_from("<I", body, md + 7)[0]
    p = md + 11
    if p + 32 * c1 + 4 > len(body):
        return "truncated primitives"
    std_prims = []
    for k in range(c1):
        _z, _ptag, _min_i, _depth, _nv, start_i, prim_cnt, ptype = struct.unpack_from("<8I", body, p + 32 * k)
        std_prims.append((k, start_i, prim_cnt, ptype))
    p += 32 * c1
    c2 = struct.unpack_from("<I", body, p)[0]
    p += 4 + 32 * c2
    if p + 4 > len(body):
        return "truncated vertex buffer header"
    vb_len = struct.unpack_from("<I", body, p)[0]
    vb_start = p + 4
    p = vb_start + vb_len
    if p + 4 > len(body):
        return "truncated index buffer header"
    ib_len = struct.unpack_from("<I", body, p)[0]
    ib_start = p + 4
    ib_end = ib_start + ib_len
    if ib_end > len(body):
        return "truncated index buffer"

    n = vb_len // stride
    if n == 0:
        return "empty mesh"
    vb = np.frombuffer(body[vb_start:vb_start + n * stride], dtype=np.uint8).reshape(n, stride)
    raw = vb[:, :8].copy().view("<i2").reshape(n, 4)
    if vfmt == 0:
        s = np.float32(skin_scale / 32767.0)
        verts = raw[:, :3].astype(np.float32) * s
    else:
        scales = np.abs(raw[:, 3].astype(np.float32)) / np.float32(262136.0)
        verts = raw[:, :3].astype(np.float32) * scales[:, None]

    idx = np.frombuffer(body[ib_start:ib_end], dtype="<u4" if is32 else "<u2").astype(np.uint32)
    tris_list, prim_list = [], []
    for k, start_i, prim_cnt, ptype in std_prims:
        if ptype != 1 or prim_cnt == 0:
            continue
        seg = idx[start_i:start_i + 3 * prim_cnt]
        m = len(seg) // 3
        if m == 0:
            continue
        tris_list.append(seg[:m * 3].reshape(m, 3))
        prim_list.append(np.full(m, k, dtype=np.int32))
    if not tris_list:
        return "no triangle lists"
    t = np.concatenate(tris_list)
    pr = np.concatenate(prim_list)
    keep = (t < n).all(axis=1) & (t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])
    t, pr = t[keep], pr[keep]
    if len(t) == 0:
        return "degenerate triangles only"

    uv_at = 16 if (vfmt == 4 or stride == 20) else 20
    if uv_at + 4 <= stride:
        uv = vb[:, uv_at:uv_at + 4].copy().view("<i2").reshape(n, 2).astype(np.float32) * np.float32(16.0 / 32767.0)
    else:
        uv = np.zeros((n, 2), dtype=np.float32)

    # Extract per-submesh material references in StandardPrimitives order (CompiledMeshMaterials / InstancingData order;
    # SubMeshIndex is a render-pass slot, not the StandardPrimitives index).
    mats = []
    q = ib_end
    while True:
        hit = body.find(B_MESH_INST, q)
        if hit < 0 or hit + 15 > len(body):
            break
        flag = body[hit + 10]
        mat_oid = struct.unpack_from("<I", body, hit + 11)[0] if flag == 1 else 0
        mats.append(_uid_bytes(mat_oid) if mat_oid else None)
        q = hit + 57

    return verts, t, uv, pr, mats


def _parse_shape(body, want_materials=False):
    """Decode AC2 MeshShape -> (verts f32 (n,3), tris u32 (m,3), layer u32[, tri_mat_idx, mat_uids]) or None."""
    try:
        p = 10
        nv = struct.unpack_from("<I", body, p)[0]
        p += 4
        if nv == 0 or p + 12 * nv > len(body):
            return None
        verts = np.frombuffer(body[p:p + 12 * nv], dtype="<f4").reshape(nv, 3).copy()
        p += 12 * nv
        nm = struct.unpack_from("<I", body, p)[0]
        p += 4 + nm + 16
        ni = struct.unpack_from("<I", body, p)[0]
        p += 4
        if p + 2 * ni > len(body):
            return None
        raw_t = np.frombuffer(body[p:p + 2 * ni], dtype="<u2").astype(np.uint32)
        m = len(raw_t) // 3
        tris = raw_t[:m * 3].reshape(m, 3)
        valid = (tris < nv).all(axis=1)
        tris = tris[valid]
        p += 2 * ni

        tri_mat_idx = None
        mat_uids = []
        if p + 4 <= len(body):
            nmi = struct.unpack_from("<I", body, p)[0]
            p += 4
            if want_materials and nmi >= m and p + nmi <= len(body):
                tri_mat_idx = np.frombuffer(body[p:p + m], dtype=np.uint8)[valid].copy()
            p += nmi
            if want_materials and p + 4 <= len(body):
                nmat = struct.unpack_from("<I", body, p)[0]
                p += 4
                for _ in range(nmat):
                    if p + 6 <= len(body) and body[p] == 1:
                        mat_uids.append(_uid_bytes(struct.unpack_from("<I", body, p + 2)[0]))
                        p += 6
                    elif p + 5 <= len(body) and body[p] == 3:
                        mat_uids.append(None)
                        p += 5
                    else:
                        break

        cfi = body.find(B_CFI, p)
        layer = struct.unpack_from("<I", body, cfi + 4)[0] if (cfi >= 0 and cfi + 8 <= len(body)) else 1
        if want_materials:
            return verts, tris, layer, tri_mat_idx, mat_uids
        return verts, tris, layer
    except Exception:  # noqa: BLE001
        return None


def _parse_guidance_edges(buf, matrix):
    """Extract world-space climb edges from an Entity's GuidanceSystem bytes -> [(a, b, n0, n1, sub)]."""
    gs = buf.find(B_GUIDANCE)
    if gs < 0:
        return []
    ef = buf.find(B_EDGE_FILTER, gs)
    if ef < 0:
        ef = len(buf)
    objs = []
    k = buf.find(B_GUIDANCE_OBJ, gs, ef)
    last = None
    while 0 <= k < ef and k + 33 <= len(buf):
        valid = buf[k + 4]
        sub, i0, i1 = struct.unpack_from("<3I", buf, k + 5)
        n0 = struct.unpack_from("<4h", buf, k + 17)[:3]
        n1 = struct.unpack_from("<4h", buf, k + 25)[:3]
        if valid:
            objs.append((sub, i0, i1, n0, n1))
        last = k + 33
        k = buf.find(B_GUIDANCE_OBJ, k + 33, ef)
    if not objs or last is None or last + 4 > len(buf):
        return []
    n_shorts = struct.unpack_from("<I", buf, last)[0]
    if n_shorts < 3 or last + 4 + 2 * n_shorts > len(buf):
        return []
    pts = (np.frombuffer(buf[last + 4:last + 4 + 2 * (n_shorts // 3 * 3)], dtype="<u2")
           .astype(np.float64).reshape(-1, 3) - 32768.0) * 0.005
    m = np.asarray(matrix, dtype=np.float64).reshape(4, 4)
    rot, trans = m[:3, :3], m[3, :3]
    out = []
    n_pts = len(pts)
    for sub, i0, i1, n0, n1 in objs:
        if i0 >= n_pts or i1 >= n_pts:
            continue
        a = pts[i0] @ rot + trans
        b = pts[i1] @ rot + trans
        wn0 = np.asarray(n0, dtype=np.float64) @ rot
        wn1 = np.asarray(n1, dtype=np.float64) @ rot
        out.append((a, b, wn0, wn1, sub))
    return out


def edges_of(archive, uids, layout=None):
    """{uid: [(a, b, n0, n1, type)]}: the climbing edges Entities of a map hold, in their own frame."""
    ap = os.path.abspath(archive)
    layout = layout or detect_layout(ap) or "ac2"
    mat_off = 11 if layout in ("acb_sp", "acr_sp") else 10
    skin_scale = 16.0 if layout == "ac2" else 10.0
    out = {}
    with Forge(ap) as f:
        for rec in f.records:
            if rec.name == "GlobalMetaFile" or len(out) == len(uids):
                continue
            d, first = decompress_record(f.read(rec))
            if d is None:
                continue
            for oid, _name, kind, body in walk_record(d, first):
                uid = _uid_bytes(oid)
                if kind == T_ENTITY and uid in uids and uid not in out and len(body) >= mat_off + 64:
                    edges = _parse_guidance_edges(body[mat_off + 64:], np.eye(4))
                    if edges:
                        n = lambda v: v / max(float(np.linalg.norm(v)), 1e-9)  # noqa: E731
                        out[uid] = [(a, b, n(n0), n(n1), sub) for a, b, n0, n1, sub in edges]
    return out


def load(archive, use_cache=True, log=print, layout=None):
    """Read an AC2 / ACB SP .forge archive into a standard ac3editor.mapdata.MapData (cached under <workspace>/cache/)."""
    ap = os.path.abspath(archive)
    layout = layout or detect_layout(ap) or "ac2"
    mat_off = 11 if layout in ("acb_sp", "acr_sp") else 10
    skin_scale = 16.0 if layout == "ac2" else 10.0
    st = os.stat(ap)
    key = f"{os.path.basename(ap)}_{st.st_size}_{int(st.st_mtime)}_{layout}_v{AC2_CACHE_VERSION}.pkl"
    cpath = os.path.join(CACHE, key)
    if use_cache and os.path.exists(cpath):
        with open(cpath, "rb") as f:
            return pickle.load(f)

    t0 = time.time()
    md = MapData(ap)
    lods, raw_meshes, skipped, kinds = {}, {}, {}, {}
    material_set, tex_sets, textures = {}, {}, {}
    skin_bodies, skel_bodies = {}, {}               # skinned meshes' and skeletons' bodies (posed after the read)
    tex_dir = os.path.join(CACHE, "textures", f"{os.path.basename(ap).rsplit('.', 1)[0]}_{layout}")
    os.makedirs(tex_dir, exist_ok=True)

    def skip(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    bad_records = 0
    with Forge(ap) as f:
        for rec in f.records:
            if rec.name == "GlobalMetaFile":
                continue
            d, first = decompress_record(f.read(rec))
            if d is None:
                bad_records += 1
                continue
            for oid, name, kind, body in walk_record(d, first):
                uid = _uid_bytes(oid)
                if uid not in kinds:
                    kinds[uid] = KNOWN_CLASS_NAMES.get(kind, f"0x{kind:08X}")
                if kind == T_TEXTURE_MAP:
                    if "Diffuse" in name or uid not in textures:
                        tpath = os.path.join(tex_dir, f"{uid.hex()}.dds")
                        if not os.path.exists(tpath):
                            dds = _dds_bytes(body)
                            if dds is not None:
                                with open(tpath, "wb") as tf:
                                    tf.write(dds)
                        if os.path.exists(tpath):
                            textures[uid] = (name, tpath)
                elif kind == T_ENTITY:
                    ent = _parse_entity(oid, name, body, rec.name, mat_off=mat_off)
                    if ent is not None:
                        md.entities.append(ent)
                    else:
                        skip("Entity not decodable")
                elif kind == T_ENTITY_GROUP:
                    ents = _parse_entity_group(oid, name, body, rec.name, mat_off=mat_off)
                    if ents:
                        md.entities.extend(ents)
                    else:
                        skip("EntityGroup not decodable")
                elif kind == T_LOD_SELECTOR:
                    if uid not in lods:
                        lods[uid] = _parse_lod_selector(body)
                elif kind == T_MESH:
                    if uid not in raw_meshes:
                        res = _parse_mesh(body, skin_scale=skin_scale)
                        if isinstance(res, str):
                            skip(res)
                        else:
                            verts, tris, uv, pr, mats = res
                            raw_meshes[uid] = (name, verts, tris)
                            md.mesh_extra[uid] = (uv, pr, mats)
                            if B_MESH_BONE in body:
                                skin_bodies[uid] = body
                elif kind == T_REAL_TREE:
                    if uid not in raw_meshes:
                        res = realtree.parse_ac2_body(body)
                        if isinstance(res, str):
                            skip(res)
                        else:
                            verts, tris, uv, pr, mats = res
                            raw_meshes[uid] = (name, verts, tris)
                            md.mesh_extra[uid] = (uv, pr, mats)
                elif kind == T_SKELETON:
                    skel_bodies.setdefault(uid, body)
                elif kind == T_MATERIAL:
                    if uid not in material_set:
                        material_set[uid] = (name, _parse_material(body))
                elif kind == T_TEXTURE_SET:
                    if uid not in tex_sets:
                        tex_sets[uid] = _parse_texture_set(body)
                elif kind == T_MESH_SHAPE:
                    if uid not in md.shapes:
                        sr = _parse_shape(body)
                        if sr is not None:
                            md.shapes[uid] = (name, sr[0], sr[1])
                            md.shape_layer[uid] = sr[2]

    used = set()
    for e in md.entities:
        mid = lods.get(e.visual, e.visual)
        more = [m for m in (lods.get(v, v) for v in e.more) if m in raw_meshes and m != mid]
        if mid in raw_meshes:
            e.mesh = mid
            used.add(mid)
            more = [m for m in more if "debug_null" not in raw_meshes[m][0].lower()]
        elif e.visual is not None:
            skip(f"visual is a {kinds.get(mid, 'object outside this archive')}")
            if more:                                # (a tree: its foliage not read, its trunk drawn)
                e.mesh = more.pop(0)
                used.add(e.mesh)
                if "VisualOff" in e.components:     # (that was the first Visual's: this one is on)
                    e.components.remove("VisualOff")
        e.more = list(dict.fromkeys(more))
        used.update(e.more)
    _pose_skinned(ap, md.entities, raw_meshes, skin_bodies, skel_bodies, skip, log)
    md.meshes = {k: v for k, v in raw_meshes.items() if k in used}
    md.mesh_extra = {k: v for k, v in md.mesh_extra.items() if k in used}

    for mid, (mname, set_id) in material_set.items():
        tmaps = [m for m in tex_sets.get(set_id, ()) if m]
        diffuse = next((m for m in tmaps if m in textures and "Diffuse" in textures[m][0]), None)
        diffuse = diffuse or next((m for m in tmaps if m in textures
                                   and "Normal" not in textures[m][0]
                                   and "Specular" not in textures[m][0]), None)
        md.materials[mid] = (mname, textures[diffuse][1] if diffuse else None)

    if bad_records:
        skipped["unreadable records"] = bad_records
    md.skipped = skipped
    log(f"read {layout.upper()} {os.path.basename(ap)}: {len(md.entities)} entities, {len(md.meshes)} meshes, "
        f"{len(md.shapes)} collision shapes, {len(textures)} textures in {time.time() - t0:.1f} s")

    os.makedirs(CACHE, exist_ok=True)
    part = f"{cpath}.{os.getpid()}.part"
    with open(part, "wb") as cf:
        pickle.dump(md, cf)
    os.replace(part, cpath)
    return md


def _pose_skinned(path, entities, raw_meshes, skin_bodies, skel_bodies, skip, log):
    """Skinned meshes (elevators...) where the game shows them: at their entity's skeleton's rest pose (skinpose.py),
    decoded with the game's own schema (gameread); without it (a wrapped exe) they stay as stored."""
    want = [(m, e.skeleton) for e in entities if e.skeleton in skel_bodies
            for m in [e.mesh] + list(e.more or []) if m in skin_bodies]
    if not want:
        return
    try:
        from ac2editor import gameread
        from ac2editor import npcview as V
        from ac3editor import skinpose
        codec = gameread.worlds_for(path).codec
    except Exception as ex:  # noqa: BLE001 - the views still open, the skinned meshes as stored
        log(f"skinned meshes left as stored (no schema to read their bones: {ex})")
        return
    poses, done = {}, {}
    for mid, sid in want:
        if mid in done:
            if done[mid] != sid:
                skip("skinned mesh shared by entities with other skeletons")
            continue
        try:
            if sid not in poses:
                poses[sid] = skinpose.skeleton_pose(codec.decode(skel_bodies[sid]).obj.fields, V._obj)
            sk = skinpose.mesh_skin(codec.decode(skin_bodies[mid]).obj.fields, V._obj)
        except Exception:  # noqa: BLE001
            skip("skinned mesh not decodable")
            continue
        v = skinpose.posed(raw_meshes[mid][1], sk, poses[sid]) if sk is not None else None
        if v is None:
            skip("skinned mesh with bones its skeleton hasn't")
            continue
        done[mid] = sid
        raw_meshes[mid] = (raw_meshes[mid][0], v) + tuple(raw_meshes[mid][2:])


def _runs(flags):
    out, start = [], None
    for i, f in enumerate(flags):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append([start, i - start])
            start = None
    if start is not None:
        out.append([start, len(flags) - start])
    return out


# what the VR Room's scripts and effects make (its maps, and those made from it): in the files at 0, 0 but not in the map
VR_MADE = re.compile(r"(GFX_.*|VRR_House_\d+_01A)$")


def climb_data(archive, log=lambda *_a: None, layout=None):
    """Climbing overlay data for an AC2 / ACB SP map in the exact format studio/engine/climbview.py returns."""
    ap = os.path.abspath(archive)
    layout = layout or detect_layout(ap) or "ac2"
    mat_off = 11 if layout in ("acb_sp", "acr_sp") else 10
    skin_scale = 16.0 if layout == "ac2" else 10.0
    st = os.stat(ap)
    ckey = (os.path.normcase(ap), st.st_size, int(st.st_mtime), layout)
    if ckey in _CLIMB_CACHE:
        return _CLIMB_CACHE[ckey]

    edges_out = []
    owners_out = []
    col_names = {}
    shape_mats = {}

    with Forge(ap) as f:
        for rec in f.records:
            if rec.name == "GlobalMetaFile":
                continue
            d, first = decompress_record(f.read(rec))
            if d is None:
                continue
            for oid, name, kind, body in walk_record(d, first):
                uid = _uid_bytes(oid)
                if kind == T_COL_MAT:
                    col_names[uid] = name
                elif kind == T_MESH_SHAPE and uid not in shape_mats:
                    sr = _parse_shape(body, want_materials=True)
                    if sr is not None and sr[3] is not None:
                        shape_mats[uid] = (sr[3], sr[4])
                elif kind == T_ENTITY and len(body) >= mat_off + 64 and body[:2] == UID_MARK and not VR_MADE.match(name):
                    m = struct.unpack_from("<16f", body, mat_off)
                    if not _plausible_matrix(m):
                        continue
                    for a, b, n0, n1, sub in _parse_guidance_edges(body[mat_off + 64:], m):
                        n = n0 if abs(float(n0[2])) <= abs(float(n1[2])) else n1
                        h = np.asarray(n[:2], dtype=np.float64)
                        h = h / max(float(np.linalg.norm(h)), 1e-9)
                        edges_out.append([round(float(v), 3) for v in (*a[:3], *b[:3])]
                                         + [int(sub), round(float(h[0]), 3), round(float(h[1]), 3)])
                        owners_out.append(uid.hex())

    noclimb, n_no, n_all = {}, 0, 0
    for sid, (idx_arr, mat_uids) in shape_mats.items():
        names = [col_names.get(mat_uids[i], "") if i < len(mat_uids) and mat_uids[i] else "" for i in idx_arr]
        flags = [n in NOT_CLIMBABLE for n in names]
        n_all += len(flags)
        if any(flags):
            noclimb[sid.hex()] = _runs(flags)
            n_no += sum(flags)

    kinds = {}
    for r in edges_out:
        kinds[r[6]] = kinds.get(r[6], 0) + 1
    res = dict(edges=edges_out, owners=owners_out, noclimb=noclimb, members={},
               counts=dict(edges=len(edges_out), kinds={str(k): v for k, v in sorted(kinds.items())},
                           collision_triangles=n_all, noclimb_triangles=n_no))
    _CLIMB_CACHE[ckey] = res
    return res
