"""Automatic discovery of AC2 world grid parameters, reusable binary templates, and shared archive IDs.

Works on any Assassin's Creed II world archive (interiors like Duomo as well as 32x32 open worlds like Toscana,
Firenze, Venezia) without hardcoded entity names or grid constants. Pure forgelib + ac2data.
"""
import collections
import lzma
import os
import pickle
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
FORGE_REPO = os.environ.get("AC3_FORGE") or os.path.join(REPO, "forgelib")
for _p in (REPO, FORGE_REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import datafile  # noqa: E402
from forge import Forge  # noqa: E402
from ac3editor import games  # noqa: E402
from ac3editor.workspace import WORK  # noqa: E402
from . import ac2data  # noqa: E402

T_GRID_CELL = ac2data._h("GridCellDataBlock")
T_AMBIENT_GRID = ac2data._h("AmbientGridCell")
T_MESH_INST_DATA = ac2data._h("MeshInstanceData")
T_COMP_MESH_INST = ac2data._h("CompiledMeshInstance")
T_MAT_INFO = ac2data._h("MeshInstanceMaterialInfo")
T_PART_NODE = ac2data._h("PartNode")
T_PARTITIONER = ac2data._h("Partitioner")

B_MESH_INST_DATA = struct.pack("<I", T_MESH_INST_DATA)
B_COMP_MESH_INST = struct.pack("<I", T_COMP_MESH_INST)
B_MAT_INFO = struct.pack("<I", T_MAT_INFO)
B_PART_NODE = struct.pack("<I", T_PART_NODE)
B_PARTITIONER = struct.pack("<I", T_PARTITIONER)

# Component type hashes whose preceding u32 inside an Entity is an owned component ID to renumber.
COMPONENT_TYPES = {
    ac2data.T_VISUAL, T_MESH_INST_DATA, ac2data.T_GUIDANCE, T_PARTITIONER,
    ac2data.T_INERT, ac2data.T_RIGID_BODY, ac2data.T_BOUNDING_VOL,
    ac2data.T_ENTITY_DESC, ac2data.T_DATA_LAYER,
    ac2data._h("LODSelectorInstance"), ac2data._h("MeshInstanceMaterialInfo"),
    ac2data._h("DynamicProperties"), ac2data._h("Object"),
}

_CELL_RE = re.compile(r"^Cell(\d+)_DataBlock$")
# Visual-only template (every placed model copies it when physics is merged per cell). The first physics-free Entity
# of a map is often a special object: Frari's was a suspended rope and the placed roofs and floors didn't show in game
# (Wetlands' first is a fake far forest). Candidates are ranked: 0 a plain door / door frame (the Duomo's
# LGS01_Duomo_BigDoor_RightPart works), 1 a full-detail ground chunk, 2 anything not special, None never.
_VIS_DOOR = re.compile(r"(?i)door|frame")
_VIS_GROUND = re.compile(r"(?i)ground.*lod0.*chunk")
_VIS_AVOID = re.compile(r"(?i)fake|lod|far|proxy|rope|chain|suspend|cloth|curtain|flag|banner|anim|cable|wire|chest|"
                        r"treasure|loot|lever|crank|trap|decal|dirt|mud|trail|puddle|water|blood|shadow|light|glow|ray|"
                        r"reflect|sun|fog|fx|particle|helper|glyph|symbol|whiteroom|critical|shit|stain")


def _vis_rank(name):
    name = name or ""
    if _VIS_GROUND.search(name):
        return 1
    if _VIS_AVOID.search(name):
        return None
    return 0 if _VIS_DOOR.search(name) else 2


def split_links(raw):
    """Split an AC2 record payload -> (links_bytes, forgelib_payload, tail_bytes) or (None, None, None)."""
    if len(raw) < 21:
        return None, None, None
    n = struct.unpack_from("<I", raw, 0)[0]
    if n > 100000:
        return None, None, None
    cut = pos = 4 + 8 * n
    if cut + 17 > len(raw):
        return None, None, None
    chunks = []
    for _ in range(2):
        if pos + 17 > len(raw):
            break
        if raw[pos + 8:pos + 15] not in ac2data.VALID_CHUNK_META and raw[pos:pos + 8] != ac2data.STD_MAGIC:
            return None, None, None
        cnt = struct.unpack_from("<H", raw, pos + 15)[0]
        hdr_end = pos + 17 + 4 * cnt
        if cnt == 0 or hdr_end > len(raw):
            return None, None, None
        body_len = sum(4 + struct.unpack_from("<HH", raw, pos + 17 + 4 * i)[1] for i in range(cnt))
        end = hdr_end + body_len
        if end > len(raw):
            return None, None, None
        chunks.append(ac2data.STD_MAGIC + raw[pos + 8:end])
        pos = end
    if not chunks:
        return None, None, None
    return raw[:cut], b"\x00\x00\x00\x00" + b"".join(chunks), raw[pos:]


def is_anvil_stamp(tail):
    if len(tail) < 17 or tail[4] != 0x5D:
        return False
    try:
        return b"AnvilToolkit" in lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(tail[4:])
    except lzma.LZMAError:
        return False


def record_name(sf):
    return bytes(sf.meta[44:160]).split(b"\x00", 1)[0].decode("latin-1")


def record_key(sf):
    return struct.unpack_from("<I", sf.entry, 8)[0]


def raw_objects(data, first):
    """Yield (oid, name, kind, start, size, fields_offset) for every object in a decompressed AC2 record."""
    if first < 2 or first > len(data):
        return
    n = struct.unpack_from("<H", data, 0)[0]
    pos = first
    for i in range(n):
        if 2 + 10 * (i + 1) > first:
            break
        oid, sz, _ = struct.unpack_from("<IIH", data, 2 + 10 * i)
        if sz < 12 or pos + sz > len(data):
            break
        kind, _, nlen = struct.unpack_from("<III", data, pos)
        name = data[pos + 12:pos + 12 + nlen].decode("latin-1", "replace")
        yield oid, name, kind, pos, sz, pos + 12 + nlen + 10
        pos += sz


def shared_ids(game="AC2", log=lambda *_a: None):
    """Set of 32-bit object IDs used in a game's shared DataPC.forge, cached under <WORK>/cache/."""
    try:
        prof = games.profile(game, "SP")
        inst = prof.install()
    except Exception:  # noqa: BLE001
        return set()
    if not inst.get("found"):
        return set()
    dp = os.path.join(inst["mp_dir"], "DataPC.forge")
    if not os.path.exists(dp):
        return set()
    st = os.stat(dp)
    tag = game.lower()
    cpath = os.path.join(WORK, "cache", f"{tag}_shared_ids_{st.st_size}_{int(st.st_mtime)}.pkl")
    if os.path.exists(cpath):
        try:
            with open(cpath, "rb") as f:
                return pickle.load(f)
        except Exception:  # noqa: BLE001
            pass

    log(f"{tag}: indexing shared DataPC.forge object IDs (once)...")
    ids = set()
    with Forge(dp) as f:
        for r in f.records:
            if r.name == "GlobalMetaFile":
                continue
            d, first = ac2data.decompress_record(f.read(r))
            if d is None or first < 2:
                continue
            n = struct.unpack_from("<H", d, 0)[0]
            for i in range(n):
                if 2 + 10 * (i + 1) > first:
                    break
                ids.add(struct.unpack_from("<I", d, 2 + 10 * i)[0])
    os.makedirs(os.path.dirname(cpath), exist_ok=True)
    part = f"{cpath}.{os.getpid()}.part"
    with open(part, "wb") as f:
        pickle.dump(ids, f)
    os.replace(part, cpath)
    return ids


def shared_ac2_ids(log=lambda *_a: None):
    """Backwards-compatible alias for AC2 shared DataPC.forge IDs."""
    return shared_ids("AC2", log=log)


def _mesh_template_ok(mblob, f0):
    """Check if a Mesh object is vfmt=3, stride=24, 4 empty tail arrays, with valid InstancingData -> first mat_id."""
    md = mblob.find(ac2data.B_MESH_DATA, f0)
    if md < 0 or md + 11 > len(mblob):
        return None
    if mblob[md + 4] != 0 or mblob[md + 5] != 3 or mblob[md + 6] != 24:
        return None
    c1 = struct.unpack_from("<I", mblob, md + 7)[0]
    p = md + 11 + 32 * c1
    if p + 4 > len(mblob):
        return None
    c2 = struct.unpack_from("<I", mblob, p)[0]
    p += 4 + 32 * c2
    if p + 4 > len(mblob):
        return None
    p += 4 + struct.unpack_from("<I", mblob, p)[0]
    if p + 4 > len(mblob):
        return None
    p += 4 + struct.unpack_from("<I", mblob, p)[0]
    if p + 20 > len(mblob) or mblob[p:p + 16] != bytes(16):
        return None
    p += 16
    n_inst = struct.unpack_from("<I", mblob, p)[0]
    if n_inst < 1 or p + 4 + 61 * n_inst + 12 > len(mblob):
        return None
    inst0 = mblob[p + 4:p + 4 + 61]
    if inst0[4:8] != ac2data.B_MESH_INST or inst0[14] != 1:
        return None
    return struct.unpack_from("<I", inst0, 15)[0]


def _extract_material_bundle(m_obj, cell_objs, cell_data, key2rec, img):
    """From a Material tuple in a cell -> dict(bytes, fields, id, set_bytes, set_fields, set_id, maps) or None.
    Rejects multi-layer (_Multi) materials and any Material that references extra in-cell objects (such as a second
    TextureSet) that would become dangling pointers when cloned into another cell."""
    if "_multi" in m_obj[1].lower():
        return None
    mb = bytes(cell_data[m_obj[3]:m_obj[3] + m_obj[4]])
    mf = m_obj[5] - m_obj[3]
    ts_b = ac2data._parse_material(mb[mf - 10:])
    if not ts_b:
        return None
    ts_id = struct.unpack("<I", ts_b)[0]
    if ts_id not in cell_objs or cell_objs[ts_id][2] != ac2data.T_TEXTURE_SET:
        return None
    so = cell_objs[ts_id]
    sb = bytes(cell_data[so[3]:so[3] + so[4]])
    sf = so[5] - so[3]
    refs = {struct.unpack_from("<I", mb, k)[0] for k in range(mf, len(mb) - 3)}
    # Reject if Material references any OTHER in-cell object (e.g. a 2nd TextureSet or local TextureMap)
    for x in refs:
        if x in cell_objs and x not in (m_obj[0], ts_id):
            return None
    # Also reject if TextureSet references any in-cell TextureMap instead of external archive records
    ts_refs = {struct.unpack_from("<I", sb, k)[0] for k in range(sf, len(sb) - 3)}
    for x in ts_refs:
        if x in cell_objs and x != ts_id:
            return None
    tmaps = {}
    extra_tex_refs = []
    for x in refs:
        if x in key2rec:
            rn = record_name(img.files[key2rec[x]])
            matched = False
            for suf in ("_DiffuseMap", "_NormalMap", "_SpecularMap"):
                if rn.endswith(suf):
                    if suf in tmaps and tmaps[suf][0] != x:
                        return None  # second diffuse/normal/specular layer -> skip multi-layer shader
                    tmaps[suf] = (x, key2rec[x])
                    matched = True
                    break
            if not matched:
                extra_tex_refs.append(x)
    if "_DiffuseMap" not in tmaps:
        return None
    return dict(bytes=mb, fields=mf, id=m_obj[0], name=m_obj[1],
                set_bytes=sb, set_fields=sf, set_id=ts_id, maps=tmaps)


def _owned_component_ids(te, body0, oid, table_ids, taken):
    """Component IDs inside an Entity blob (u32 immediately before a component type hash) that must be renumbered."""
    old = [oid]
    for k in range(body0 + 4, len(te) - 3):
        t = struct.unpack_from("<I", te, k)[0]
        if t in COMPONENT_TYPES:
            sub = struct.unpack_from("<I", te, k - 4)[0]
            if sub > 0xFFFF and sub not in old and sub not in table_ids and sub not in taken:
                old.append(sub)
    return old


def _entity_has_clean_visual_and_bv(te, body0, cell_objs):
    """Verify an Entity has direct Mesh Visual, CompiledMeshInstance, MeshInstanceMaterialInfo, Scale=1, BoundingVolume."""
    vp = te.find(ac2data.B_VISUAL, body0)
    if vp < 0 or vp + 20 > len(te) or te[vp + 5] != 1:
        return None
    mesh_id = struct.unpack_from("<I", te, vp + 7)[0]
    if mesh_id not in cell_objs or cell_objs[mesh_id][2] != ac2data.T_MESH:
        return None
    if te[vp + 11] != 0 or te[vp + 16:vp + 20] != B_MESH_INST_DATA:
        return None
    cmi = te.find(B_COMP_MESH_INST, body0)
    if cmi < 0 or cmi + 14 > len(te):
        return None
    mi = te.find(B_MAT_INFO, body0)
    if mi < 8:
        return None
    bv = te.find(ac2data.B_BOUNDING_VOL, body0)
    if bv < body0 + 10 or bv + 28 > len(te):
        return None
    scale = struct.unpack_from("<f", te, bv - 8)[0]
    if abs(scale - 1.0) > 1e-4:
        return None
    # Reject mission/sequence/interior-gated entities (DataLayerFilter with n_layers != 0 would hide placed objects in free-roam!)
    dl = te.find(ac2data.B_DATA_LAYER, body0)
    if dl >= 0 and dl + 8 <= len(te) and struct.unpack_from("<I", te, dl + 4)[0] != 0:
        return None
    return mesh_id, bv


def _entity_has_clean_physics(te, body0, bv, cell_objs, layout="ac2"):
    """Verify an Entity has clean InertComponent + RigidBody -> MeshShape + GuidanceSystem + EdgeFilter + Partitioner."""
    ic = te.find(ac2data.B_INERT, body0)
    if ic < 0 or bv <= ic:
        return None
    if layout == "acb_sp":
        if (bv - ic) not in (187, 191) or te[ic + 145] not in (0x03, 0x05):
            return None
    elif layout == "acr_sp":
        if (bv - ic) not in (189, 193):
            return None
    else:
        if bv - ic != 176 or te[ic + 131] != 0x05:
            return None
    rb = te.find(ac2data.B_RIGID_BODY, ic, bv)
    if rb < 0 or rb + 26 > len(te) or te[rb + 20] != 1:
        return None
    shape_id = struct.unpack_from("<I", te, rb + 22)[0]
    if shape_id not in cell_objs or cell_objs[shape_id][2] != ac2data.T_MESH_SHAPE:
        return None
    gs = te.find(ac2data.B_GUIDANCE, body0, ic)
    if gs < 0:
        return None
    n_old = struct.unpack_from("<I", te, gs + 5)[0]
    p = gs + 9 + 37 * n_old
    if p + 4 > len(te):
        return None
    npts = struct.unpack_from("<I", te, p)[0]
    p += 4 + 2 * npts
    if p + 33 > len(te) or te[p + 4:p + 8] != ac2data.B_EDGE_FILTER:
        return None
    pt = te.find(B_PARTITIONER, p + 27, ic)
    if pt != p + 27 + 6:
        return None
    return shape_id


def _infer_grid(cell_bounds, entity_samples=()):
    """Infer (origin_x, origin_y, cell_size, cols) from AmbientGridCell bounds or Entity (cell_no, x, y) samples."""
    l0 = [(cn, x0, y0, sx) for cn, x0, y0, sx, sy in cell_bounds if abs(sx - 32.0) < 0.5 and abs(sy - 32.0) < 0.5]
    if l0:
        cs = round(l0[0][3])
        best = None
        for cols in (8, 16, 32, 64):
            cand = [(cn, x0, y0) for cn, x0, y0, _ in l0 if 0 <= cn < cols * cols]
            if not cand:
                continue
            origins = collections.Counter((round(x0 - cs * (cn % cols), 2), round(y0 - cs * (cn // cols), 2))
                                          for cn, x0, y0 in cand)
            (ox, oy), hits = origins.most_common(1)[0]
            score = (hits / len(l0), hits, -cols)
            if best is None or score > best[0]:
                best = (score, (float(ox), float(oy), float(cs), cols))
        if best:
            return best[1]

    # Open-world AC2 maps have no AmbientGridCell: infer (ox, oy, 32.0, cols) from Entity world (x, y) positions.
    import math
    cs = 32.0
    pts = [(cn, x, y) for cn, x, y in entity_samples if abs(x) > 1e-3 or abs(y) > 1e-3]
    if pts:
        best = None
        for cols in (8, 16, 32, 64):
            cand = [(cn, x, y) for cn, x, y in pts if 0 <= cn < cols * cols]
            if not cand:
                continue
            origins = collections.Counter((cs * math.floor(x / cs) - cs * (cn % cols),
                                           cs * math.floor(y / cs) - cs * (cn // cols))
                                          for cn, x, y in cand)
            (ox, oy), hits = origins.most_common(1)[0]
            score = (hits / len(pts), hits, -cols)
            if best is None or score > best[0]:
                best = (score, (float(ox), float(oy), cs, cols))
        if best:
            return best[1]
    return (-128.0, -96.0, 32.0, 8)


def discover_world(img, plain, taken, log=print, layout="ac2", grid=None, lent=None):
    """Auto-discover grid parameters and binary templates from an AC2 / ACB SP ArchiveImage + decompressed `plain` map.

    `plain`: {rec_index: (links, data, first, tail)}.
    lent(): templates of another world of the game (acr.lent_templates), for the ones this one lacks.
    Returns a dict with:
      grid: (ox, oy, cell_size, cols)
      solid_t: solid Entity + Mesh + MeshShape + CollisionMaterial template info
      vis_t: visual-only Entity template info (or None)
      opaque_t: opaque Material bundle (with _DiffuseMap/_NormalMap/_SpecularMap)
      alpha_t: AlphaTest Material bundle (or None)
      blend_t: AlphaBlend Material bundle (or None)
      tex_fmt: {3: rec_idx_dxt1, 4: rec_idx_dxt3, 5: rec_idx_dxt5, 'normal': rec_idx, 'spec': rec_idx}
      cell_template_rec: rec_index of a level-0 cell with GridCellDataBlock + AmbientGridCell
      extra_rows: {oid: [oid, bytes]} (e.g. CollisionMaterial) to copy into every touched cell
      ext_links: {oid: link_kind} (e.g. zone cubemap) to add to every touched cell's links
    """
    key2rec = {record_key(sf): i for i, sf in enumerate(img.files)}
    rec_of = {record_name(sf): i for i, sf in enumerate(img.files)}

    mat_shift = 1 if layout in ("acb_sp", "acr_sp") else 0
    cell_bounds = []
    entity_samples = []
    l0_cell_cands = []  # (cno, ri, is_empty)
    empty_cell_rec = None
    any_l0_cell_rec = None
    tex_fmt = {}  # 3/4/5 -> rec_idx, 'normal' -> rec_idx, 'spec' -> rec_idx
    col_mats = {}  # oid -> (name, raw_bytes)

    # Pass 1: TextureMap format templates, CollisionMaterials, AmbientGridCell bounds, entity positions, empty cell template.
    for ri, (_l, data, first, _t) in plain.items():
        rn = record_name(img.files[ri])
        m = _CELL_RE.match(rn)
        if m:
            cno = int(m.group(1))
            objs = list(raw_objects(data, first))
            if not objs or objs[0][2] != T_GRID_CELL:
                continue
            amb = next((o for o in objs if o[2] == T_AMBIENT_GRID), None)
            if amb is not None and amb[5] + 32 <= amb[3] + amb[4]:
                x0, y0, _z0, x1, y1, _z1 = struct.unpack_from("<6f", data, amb[5] + 8)
                sx, sy = x1 - x0, y1 - y0
                if sx > 1.0 and sy > 1.0:
                    cell_bounds.append((cno, x0, y0, sx, sy))
                    if abs(sx - 32.0) < 0.5 and abs(sy - 32.0) < 0.5:
                        if any_l0_cell_rec is None:
                            any_l0_cell_rec = ri
                        if len(objs) == 2 and objs[1][2] == T_AMBIENT_GRID and empty_cell_rec is None:
                            empty_cell_rec = ri
            else:
                l0_cell_cands.append((cno, ri, len(objs) == 1))
            ent_sampled = 0
            for o in objs:
                if o[2] == ac2data.T_COL_MAT and o[0] not in col_mats:
                    col_mats[o[0]] = (o[1], bytes(data[o[3]:o[3] + o[4]]))
                elif o[2] == ac2data.T_ENTITY and ent_sampled < 4 and o[5] + mat_shift + 64 <= o[3] + o[4]:
                    x, y = struct.unpack_from("<2f", data, o[5] + mat_shift + 48)
                    if abs(x) < 10000 and abs(y) < 10000:
                        entity_samples.append((cno, x, y))
                        ent_sampled += 1
            continue

        # Single-object TextureMap records
        if rn.endswith(("_DiffuseMap", "_NormalMap", "_SpecularMap")):
            objs = list(raw_objects(data, first))
            if len(objs) != 1 or objs[0][2] != ac2data.T_TEXTURE_MAP:
                continue
            tf = objs[0][5]
            ctm = data.find(ac2data.B_COMPILED_TEX, tf, tf + 80)
            if ctm < 0 or ctm + 8 > len(data):
                continue
            w_, h_, _dp, pf = struct.unpack_from("<4I", data, tf)
            dlen = struct.unpack_from("<I", data, ctm + 4)[0]
            if rn.endswith("_DiffuseMap"):
                if pf == 3 and tex_fmt.get(3) is None and dlen >= max(1, w_ // 4) * max(1, h_ // 4) * 8:
                    tex_fmt[3] = ri
                elif pf == 2 and "dxt1_alt" not in tex_fmt and dlen >= max(1, w_ // 4) * max(1, h_ // 4) * 8:
                    tex_fmt["dxt1_alt"] = ri
                elif pf == 4 and 4 not in tex_fmt and dlen >= max(1, w_ // 4) * max(1, h_ // 4) * 16:
                    tex_fmt[4] = ri
                elif pf == 5 and 5 not in tex_fmt and dlen >= max(1, w_ // 4) * max(1, h_ // 4) * 16:
                    tex_fmt[5] = ri
            elif rn.endswith("_NormalMap") and "normal" not in tex_fmt:
                if pf in (2, 3) and dlen >= max(1, w_ // 4) * max(1, h_ // 4) * 8:
                    tex_fmt["normal"] = ri
            elif rn.endswith("_SpecularMap") and "spec" not in tex_fmt:
                if pf in (2, 3) and dlen >= max(1, w_ // 4) * max(1, h_ // 4) * 8:
                    tex_fmt["spec"] = ri

    grid = grid or _infer_grid(cell_bounds, entity_samples)
    max_l0 = grid[3] * grid[3]
    for cno, ri, is_empty in l0_cell_cands:
        if cno < max_l0:
            if any_l0_cell_rec is None:
                any_l0_cell_rec = ri
            if is_empty and empty_cell_rec is None:
                empty_cell_rec = ri

    # Pick preferred CollisionMaterial (exact Stone_Clean / Marble first, avoiding NoCam variants).
    pref_cm_id = None
    for exact in ("Stone_Clean", "Marble", "Stone"):
        pref_cm_id = next((oid for oid, (nm, _) in col_mats.items() if nm.lower() == exact.lower()), None)
        if pref_cm_id is not None:
            break
    if pref_cm_id is None:
        for kw in ("stone", "marble", "wood"):
            pref_cm_id = next((oid for oid, (nm, _) in col_mats.items()
                               if kw in nm.lower() and "nocam" not in nm.lower()), None)
            if pref_cm_id is not None:
                break
    if pref_cm_id is None and col_mats:
        pref_cm_id = next(iter(col_mats))

    # Pass 2: Find clean solid_t, vis_t, mesh_vfmt3_bytes, opaque_t, alpha_t, blend_t in level-0 cells.
    solid_t = None
    vis_t = None
    vis_rank = 99                                   # (_vis_rank of vis_t: 0 is the best)
    mesh_vfmt3_bytes = None
    opaque_t = None
    alpha_t = None
    blend_t = None

    for ri, (links, data, first, _t) in plain.items():
        rn = record_name(img.files[ri])
        m = _CELL_RE.match(rn)
        if not m or int(m.group(1)) >= max_l0:
            continue
        objs = list(raw_objects(data, first))
        if not objs or objs[0][2] != T_GRID_CELL:
            continue
        by_id = {o[0]: o for o in objs}
        table_ids = set(by_id)

        # Scan Meshes for vfmt=3 Mesh template and MaterialType 0 (Opaque), 1 (AlphaTest), and 2 (AlphaBlend) material templates
        if mesh_vfmt3_bytes is None or opaque_t is None or alpha_t is None or blend_t is None:
            for o in objs:
                if o[2] != ac2data.T_MESH:
                    continue
                mb = bytes(data[o[3]:o[3] + o[4]])
                mf0 = o[5] - o[3]
                if mesh_vfmt3_bytes is None and _mesh_template_ok(mb, mf0) is not None:
                    mesh_vfmt3_bytes = mb
                if opaque_t is not None and "_NormalMap" in opaque_t["maps"] and alpha_t is not None and blend_t is not None:
                    continue
                q = mf0
                while True:
                    hit = mb.find(ac2data.B_MESH_INST, q)
                    if hit < 0 or hit + 15 > len(mb):
                        break
                    mtype = mb[hit + 7]
                    fl = mb[hit + 10]
                    if fl == 1:
                        mid = struct.unpack_from("<I", mb, hit + 11)[0]
                        if mid in by_id and by_id[mid][2] == ac2data.T_MATERIAL:
                            if mtype == 0 and (opaque_t is None or "_NormalMap" not in opaque_t["maps"]):
                                cand = _extract_material_bundle(by_id[mid], by_id, data, key2rec, img)
                                if cand is not None:
                                    if opaque_t is None or ("_NormalMap" in cand["maps"] and "_SpecularMap" in cand["maps"]):
                                        opaque_t = dict(cand, cell_links=links)
                            elif mtype == 1 and (alpha_t is None or "alpha" not in alpha_t["name"].lower()):
                                cand = _extract_material_bundle(by_id[mid], by_id, data, key2rec, img)
                                if cand is not None:
                                    if alpha_t is None or "alpha" in cand["name"].lower():
                                        # Enforce clean cutout defaults (AlphaTestValue=96, AlphaTestEnabled=1, TwoSided=1)
                                        if layout == "acr_sp":
                                            from . import acr
                                            cand["bytes"] = acr.set_cutout(cand["bytes"], cand["fields"])
                                            alpha_t = dict(cand, cell_links=links)
                                            q = hit + 57
                                            continue
                                        am = bytearray(cand["bytes"])
                                        af = cand["fields"]
                                        if af + 44 <= len(am):
                                            am[af + 30] = 96
                                            am[af + 42] = 1
                                            am[af + 43] = 1
                                            cand["bytes"] = bytes(am)
                                        alpha_t = dict(cand, cell_links=links)
                            elif mtype == 2 and blend_t is None:
                                cand = _extract_material_bundle(by_id[mid], by_id, data, key2rec, img)
                                if cand is not None:
                                    blend_t = dict(cand, cell_links=links)
                    q = hit + 57

        # Scan Entities for solid_t and vis_t (decoupled from vfmt=3 Mesh and opaque_t Material so free-roam dl=0 entities qualify)
        if solid_t is None or vis_rank > 0:
            for o in objs:
                if o[2] != ac2data.T_ENTITY:
                    continue
                te = bytes(data[o[3]:o[3] + o[4]])
                body0 = o[5] - o[3]
                vbv = _entity_has_clean_visual_and_bv(te, body0, by_id)
                if vbv is None:
                    continue
                mesh_id, bv = vbv
                mi_pos = te.find(B_MAT_INFO, body0)
                if mi_pos < 8 or mi_pos + 20 > len(te):
                    continue
                el0 = te[mi_pos - 4:mi_pos + 20]
                if len(el0) < 24 or el0[14:18] != el0[20:24]:
                    continue
                ent_mat_id = struct.unpack_from("<I", el0, 14)[0]
                if ent_mat_id == 0:
                    continue

                has_inert = te.find(ac2data.B_INERT, body0) >= 0
                has_rb = te.find(ac2data.B_RIGID_BODY, body0) >= 0
                has_gs = te.find(ac2data.B_GUIDANCE, body0) >= 0

                rank = _vis_rank(o[1])
                if not has_inert and not has_rb and not has_gs and rank is not None and rank < vis_rank:
                    vis_rank = rank
                    vold = _owned_component_ids(te, body0, o[0], table_ids, taken)
                    vis_t = dict(te0=te, body0=body0, old=vold, mesh=mesh_id, mat=ent_mat_id, name=o[1], cell_rec=ri)

                if has_inert and has_rb and has_gs and (solid_t is None or "anim" in solid_t["name"].lower()):
                    shape_id = _entity_has_clean_physics(te, body0, bv, by_id, layout=layout)
                    if shape_id is None:
                        continue
                    if solid_t is not None and "anim" in o[1].lower():
                        continue
                    so = by_id[shape_id]
                    sblob = bytes(data[so[3]:so[3] + so[4]])
                    sold = _owned_component_ids(te, body0, o[0], table_ids, taken)
                    solid_t = dict(
                        te0=te, body0=body0, old=sold, mesh=mesh_id, mesh_bytes=None,
                        shape=shape_id, shape_bytes=sblob, mat=ent_mat_id, name=o[1],
                        cell_rec=ri, cell_links=links,
                    )

        if solid_t and vis_rank == 0 and mesh_vfmt3_bytes is not None and opaque_t and "_NormalMap" in opaque_t["maps"] and alpha_t and blend_t:
            break

    more = lent() if lent is not None and (solid_t is None or mesh_vfmt3_bytes is None or opaque_t is None) else None
    if more:
        mesh_vfmt3_bytes = mesh_vfmt3_bytes or more["solid_t"]["mesh_bytes"]
        solid_t = solid_t or dict(more["solid_t"])
        vis_t = vis_t or more.get("vis_t")
        opaque_t = opaque_t or more["opaque_t"]
    if solid_t is None or mesh_vfmt3_bytes is None:
        raise RuntimeError("Could not find a suitable free-roam solid Entity or vfmt=3 Mesh template in this archive")
    solid_t["mesh_bytes"] = mesh_vfmt3_bytes
    if opaque_t is None:
        raise RuntimeError("Could not find a suitable opaque Material template in this AC2 archive")

    # Patch solid_t.shape_bytes so its CollisionMaterial ALWAYS points to a known CollisionMaterial present in this archive
    # (prevents dangling CollisionMaterial refs like Toscana's 'Carpet' in Treasure).
    extra_rows = {}
    if pref_cm_id is not None:
        sblob = bytearray(solid_t["shape_bytes"])
        sf0 = 12 + struct.unpack_from("<I", sblob, 8)[0] + 10
        p = sf0
        nv = struct.unpack_from("<I", sblob, p)[0]; p += 4 + 12 * nv
        nm = struct.unpack_from("<I", sblob, p)[0]; p += 4 + nm + 16
        ni = struct.unpack_from("<I", sblob, p)[0]; p += 4 + 2 * ni
        nmi = struct.unpack_from("<I", sblob, p)[0]; p += 4 + nmi
        cfi = bytes(sblob).find(ac2data.B_CFI, p)
        if cfi >= p + 4:
            # Replace Materials list with a single entry pointing to pref_cm_id, preserving the 4-byte inline prefix (0)
            # immediately preceding CollisionFilterInfo!
            new_mats = struct.pack("<IHI", 1, 1, pref_cm_id)
            sblob = sblob[:p] + new_mats + sblob[cfi - 4:]
            nl = struct.unpack_from("<I", sblob, 8)[0]
            struct.pack_into("<I", sblob, 4, len(sblob) - nl - 13)
            solid_t["shape_bytes"] = bytes(sblob)
        extra_rows[pref_cm_id] = [pref_cm_id, col_mats[pref_cm_id][1]]
    elif more and layout == "acb_sp":
        extra_rows.update(more["extra"])

    # External links required by opaque_t Material (e.g. zone cubemap + shader template links)
    ext_links = {}
    for bundle in (opaque_t, alpha_t, blend_t):
        if bundle is None:
            continue
        cl = bundle.get("cell_links", solid_t["cell_links"])
        n_cl = struct.unpack_from("<I", cl, 0)[0]
        t_links = dict(struct.unpack_from("<II", cl, 4 + 8 * j) for j in range(n_cl))
        skip_maps = {v[0] for v in bundle["maps"].values()}
        mb, mf = bundle["bytes"], bundle["fields"]
        if layout == "acr_sp":                  # (its TextureSet can name more pictures than the three replaced)
            mb, mf = mb[mf:] + bundle["set_bytes"][bundle["set_fields"]:], 0
        for k in range(mf, len(mb) - 3):
            x = struct.unpack_from("<I", mb, k)[0]
            if x in t_links and x not in skip_maps:
                ext_links[x] = t_links[x]

    # Ensure normal/spec/dxt1 texture templates exist
    if 3 not in tex_fmt and "dxt1_alt" in tex_fmt:
        tex_fmt[3] = tex_fmt["dxt1_alt"]
    own_maps = {} if opaque_t.get("lent") else opaque_t["maps"]
    if "_NormalMap" in own_maps:
        tex_fmt.setdefault("normal", opaque_t["maps"]["_NormalMap"][1])
    if "_SpecularMap" in own_maps:
        tex_fmt.setdefault("spec", opaque_t["maps"]["_SpecularMap"][1])
    if "_DiffuseMap" in own_maps:
        tex_fmt.setdefault(3, opaque_t["maps"]["_DiffuseMap"][1])

    cell_template_rec = empty_cell_rec if empty_cell_rec is not None else any_l0_cell_rec
    log(f"ac2 templates: grid={grid}, solid={solid_t['name']}, vis={vis_t['name'] if vis_t else None}, "
        f"alpha={alpha_t['name'] if alpha_t else None}, blend={blend_t['name'] if blend_t else None}, "
        f"colmat={col_mats[pref_cm_id][0] if pref_cm_id else None}, "
        f"tex_fmt={sorted(k for k in tex_fmt if isinstance(k, int))}")

    return dict(
        grid=grid,
        solid_t=solid_t,
        vis_t=vis_t,
        opaque_t=opaque_t,
        alpha_t=alpha_t,
        blend_t=blend_t,
        tex_fmt=tex_fmt,
        cell_template_rec=cell_template_rec,
        extra_rows=extra_rows,
        ext_links=ext_links,
        key2rec=key2rec,
        rec_of=rec_of,
    )
