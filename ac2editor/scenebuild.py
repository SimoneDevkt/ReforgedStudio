"""Reforged Studio build backend for Assassin's Creed II maps.

Supports:
* Library asset placement (`places`) with instancing, auto-split > 65,535 verts, UV wrapping, multi-ShadowPrimitives,
  AlphaTest/AlphaBlend/Opaque materials, Havok 6.5 MOPP collision, generated/native climbing with 14-bit cell budget,
  automatic cell creation, and optional/automatic per-cell static physics merging (`merge_physics`).
* Vanilla AC2 object edits (`moves`, `removes`, `copies`) including automatic un-merging from open-world
  `MultiInertComponent` compound shapes (rebuilding their MOPP over remaining entries), cross-cell dependency copying
  for duplicates, and `FakeCellIndex = 0xFFFF` / `IsMerged = 0` enforcement.
* Comprehensive read-back verification (`verify`).
"""
import bisect
import math
import json
import os
import re
import secrets
import struct
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
FORGE_REPO = os.environ.get("AC3_FORGE") or os.path.join(REPO, "forgelib")
ENGINE_DIR = os.path.join(REPO, "studio", "engine")
for _p in (REPO, FORGE_REPO, ENGINE_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import datafile  # noqa: E402
import forge_write  # noqa: E402
from ac3editor import climb, materials as ac3_materials, mopp, scenebuild as ac3_scenebuild  # noqa: E402
from ac3editor.workspace import WORK  # noqa: E402
from . import ac2data, templates  # noqa: E402

HELPER_MATERIALS = ("blendstatic", "ShadeBall", "Lock_disable",
                    # the Animus walls round a map (effects of their own game: elsewhere, solid white walls) and debug
                    # markers - the app's NOT_DRAWN list (main.cpp)
                    "DominationBorder", "AC2MP_Oob", "OutOfMemory_Wall", "GFX_Debug_Global", "GFX_Group_Selection")
PART_BUDGET = 40000          # vertex budget before UV-fix duplication (AC2 16-bit index cap: 65,535)
COL_MERGE_VERT_BUDGET = 55000  # collision vertex budget per merged per-cell MeshShape (< 65,535)
MERGE_PHYSICS_THRESHOLD = 64   # auto-enable per-cell static collision merging above this many solid placements
LEDGE_BUDGET = 500           # max generated ledges per model part
CELL_EDGE_BUDGET = 4000      # per-cell climbing edge cap (AC2 14-bit nearby-edge array: 16,383)
CELL_OBJ_WARN = 9500         # AC2 practical per-cell object cap (~10,000)
CELL_MIB_WARN = 65.0         # AC2 measured cell decompressed MiB ceiling (~74 MiB ok, 155 MiB crash)
RIGID_BODY_CAP = 16000       # AC2 14-bit hkpRigidBody* array limit (16,383)

_AT_RE = re.compile(r"(^|_)AT($|_)")

T_MULTI_INERT = ac2data._h("MultiInertComponent")
B_MULTI_INERT = struct.pack("<I", T_MULTI_INERT)
B_MESH_PRIM = struct.pack("<I", ac2data.T_MESH_PRIMITIVE)


# -------------------------------------------------------------------------------------- binary helpers --

def _header(kind, name, oid, body):
    nm = name.encode("ascii", "replace")
    out = bytearray(struct.pack("<III", kind, 0, len(nm)) + nm + b"\x00\x01" + struct.pack("<II", oid, kind) + body)
    struct.pack_into("<I", out, 4, len(out) - len(nm) - 13)
    return out


def _fields_at(obj):
    nl = struct.unpack_from("<I", obj, 8)[0]
    return 12 + nl + 10


def _sanitize_name(name, fallback="AC2_Placed"):
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "_", (name or "").strip()).strip("_")
    return (clean or fallback)[:96]


def _uid_u32(hex_uid):
    b = bytes.fromhex(hex_uid)
    return struct.unpack("<I", b)[0]


def _clear_is_merged(buf, body_off, layout="ac2"):
    """Clear InertComponent::IsMerged = 0 in-place (offset differs between AC2 and ACB SP)."""
    bv = buf.find(ac2data.B_BOUNDING_VOL, body_off)
    ic = buf.find(ac2data.B_INERT, body_off)
    if ic < body_off or bv <= ic:
        return
    if layout == "acb_sp":
        if (bv - ic) in (187, 191) and bv >= body_off + 41:
            buf[bv - 41] = 0
    elif layout == "acr_sp":
        if (bv - ic) in (189, 193):
            buf[bv - 42] = 0
    else:
        if bv - ic == 176 and buf[ic + 131] == 0x05:
            buf[ic + 136] = 0


def _is_merged_flag_ok(blob, b0, layout="ac2", want_solid=None):
    """Return True if InertComponent::IsMerged is 0 (and InertComponent is present when want_solid is True)."""
    bv = blob.find(ac2data.B_BOUNDING_VOL, b0)
    ic = blob.find(ac2data.B_INERT, b0)
    if want_solid is True:
        if ic < 0 or bv <= ic:
            return False
        if layout == "acb_sp":
            return (bv - ic) in (187, 191) and blob[bv - 41] == 0
        if layout == "acr_sp":
            return (bv - ic) in (189, 193) and blob[bv - 42] == 0
        return bv - ic == 176 and blob[ic + 136] == 0
    if ic >= 0 and bv > ic:
        if layout == "acb_sp":
            if (bv - ic) in (187, 191):
                return blob[bv - 41] == 0
        elif layout == "acr_sp":
            if (bv - ic) in (189, 193):
                return blob[bv - 42] == 0
        else:
            if bv - ic == 176 and blob[ic + 131] == 0x05:
                return blob[ic + 136] == 0
    return True


def _turn_box(buf, start, end, old, new):
    """Turn an Entity's BoundingVolume (inside buf[start:end]) from matrix `old` to `new`: the game adds the pivot to
    the box but doesn't turn it, so the file holds the turned model's (the games' own objects do). Left alone, the
    object is hidden by a box that is somewhere else."""
    turn = np.linalg.inv(np.asarray(old, np.float64).reshape(4, 4)[:3, :3]) @ np.asarray(new, np.float64).reshape(4, 4)[:3, :3]
    if not np.isfinite(turn).all() or np.allclose(turn, np.eye(3), atol=1e-5):
        return
    p = end
    while True:                                     # its own: the last one right before an EntityDescriptor
        p = buf.rfind(ac2data.B_BOUNDING_VOL, start, p)
        if p < 0:
            return
        if buf[p + 36:p + 40] == ac2data.B_ENTITY_DESC:
            break
    v = np.array(struct.unpack_from("<6f", buf, p + 4), np.float64).reshape(2, 3)
    box = np.array([[v[i >> k & 1, k] for k in range(3)] for i in range(8)]) @ turn
    struct.pack_into("<6f", buf, p + 4, *box.min(0), *box.max(0))


def _set_entity_matrix_and_flags(blob, body_off, matrix, clear_merged=True, layout="ac2"):
    """Update an Entity's GlobalMatrix, FakeCellIndex = 0xFFFF, and optionally InertComponent::IsMerged = 0."""
    if layout == "acr_sp":
        from . import acr
        return acr.edit_blob(blob, body_off, matrix)
    out = bytearray(blob)
    mat_off = body_off + (1 if layout == "acb_sp" else 0)
    M4 = np.asarray(matrix, dtype=np.float64).reshape(4, 4)
    m = list(struct.unpack_from("<16f", out, mat_off))
    _turn_box(out, body_off, len(out), m, M4)
    m[0:3], m[4:7], m[8:11] = list(M4[0, :3]), list(M4[1, :3]), list(M4[2, :3])
    m[12], m[13], m[14] = float(M4[3, 0]), float(M4[3, 1]), float(M4[3, 2])
    m[3], m[7], m[11], m[15] = 0.0, 0.0, 0.0, 1.0
    struct.pack_into("<16f", out, mat_off, *m)
    bv = out.find(ac2data.B_BOUNDING_VOL, body_off)
    if bv >= body_off + 10 and abs(struct.unpack_from("<f", out, bv - 8)[0] - 1.0) < 1e-3:
        struct.pack_into("<H", out, bv - 10, 0xFFFF)
    if clear_merged:
        _clear_is_merged(out, body_off, layout=layout)
    return out


# ----------------------------------------------------------------------- MultiInertComponent unmerging --

BOX_MIN_EXTENT = 0.5         # metres: an Entity's BoundingVolume is never thinner than this on any axis


def _bounding_box(points):
    """Local (lo, hi) box for an Entity's BoundingVolume, each axis at least BOX_MIN_EXTENT thick: AC2 doesn't draw
    an object whose box is flat (a roof, floor or road plane: zero height), so it's padded around its middle."""
    lo, hi = points.min(0).astype(np.float64), points.max(0).astype(np.float64)
    pad = np.maximum(0.0, BOX_MIN_EXTENT - (hi - lo)) / 2.0
    return (*(lo - pad), *(hi + pad))


def _entity_world_aabb(ent_blob, ent_body, shape_blob=None, shape_body=None, layout="ac2"):
    """Compute world-space (lo, hi) AABB of an entity from its MeshShape (preferred) or BoundingVolume."""
    mat_off = ent_body + (1 if layout in ("acb_sp", "acr_sp") else 0)
    m = np.asarray(struct.unpack_from("<16f", ent_blob, mat_off), dtype=np.float64).reshape(4, 4)
    lo = hi = None
    if shape_blob is not None and shape_body is not None and len(shape_blob) >= shape_body + 32:
        # MeshShape ends with MinLocalAABBox (4f) + MaxLocalAABBox (4f)
        lo = np.asarray(struct.unpack_from("<3f", shape_blob, len(shape_blob) - 32), dtype=np.float64)
        hi = np.asarray(struct.unpack_from("<3f", shape_blob, len(shape_blob) - 16), dtype=np.float64)
    if lo is None:
        bv = ent_blob.find(ac2data.B_BOUNDING_VOL, ent_body)
        if bv >= 0 and bv + 28 <= len(ent_blob):
            vals = struct.unpack_from("<6f", ent_blob, bv + 4)
            # (the box is already turned: only moved)
            return m[3, :3] + np.asarray(vals[:3], dtype=np.float64), m[3, :3] + np.asarray(vals[3:], dtype=np.float64)
    if lo is None:
        p = m[3, :3]
        return p - 0.5, p + 0.5
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    w = corners @ m[:3, :3] + m[3, :3]
    return w.min(0), w.max(0)


def _prune_multi_inert(rows, remove_entity_uids, layout="ac2"):
    """Remove any entity UIDs in `remove_entity_uids` from every MultiInertComponent carrier in `rows`.

    Rebuilds the MultiInertComponent's Havok MOPP over the remaining (Entity, Shape) pairs' world AABBs.
    Returns (removed_carrier_uids_set, pruned_entry_count).
    """
    if not remove_entity_uids:
        return set(), 0
    by_id = {r[0]: bytes(r[1]) for r in rows}
    removed_carriers = set()
    pruned = 0

    for row in rows:
        blob = bytes(row[1])
        mi = blob.find(B_MULTI_INERT)
        if mi < 0:
            continue
        p0 = mi + 20
        if p0 + 4 > len(blob):
            continue
        n1 = struct.unpack_from("<I", blob, p0)[0]
        p1 = p0 + 4 + 5 * n1
        if p1 + 4 > len(blob):
            continue
        n2 = struct.unpack_from("<I", blob, p1)[0]
        if n1 != n2 or n1 == 0:
            continue
        p2 = p1 + 4 + 6 * n2
        if p2 + 4 > len(blob):
            continue
        mlen = struct.unpack_from("<I", blob, p2)[0]
        m_end = p2 + 4 + mlen + 16
        if m_end > len(blob):
            continue

        ents = [struct.unpack_from("<BI", blob, p0 + 4 + 5 * i) for i in range(n1)]
        shapes = [struct.unpack_from("<HI", blob, p1 + 4 + 6 * i) for i in range(n2)]
        keep_idx = [i for i, (_fl, eid) in enumerate(ents) if eid not in remove_entity_uids]
        if len(keep_idx) == n1:
            continue

        pruned += n1 - len(keep_idx)
        if not keep_idx:
            removed_carriers.add(row[0])
            continue

        kept_ents = [ents[i] for i in keep_idx]
        kept_shapes = [shapes[i] for i in keep_idx]
        # Build proxy triangles (one per kept box with identical AABB) for mopp.build -> keys 0..len(kept)-1
        los, his = [], []
        for (_ef, eid), (_sf, sid) in zip(kept_ents, kept_shapes):
            eb = by_id.get(eid)
            sb = by_id.get(sid)
            if eb is not None:
                lo, hi = _entity_world_aabb(eb, _fields_at(eb), sb, _fields_at(sb) if sb else None, layout=layout)
            else:
                lo, hi = np.zeros(3), np.ones(3)
            los.append(lo)
            his.append(hi)
        nk = len(los)
        code, (ox, oy, oz, sc) = mopp.build_boxes(los, his)

        new_mid = (
            struct.pack("<I", nk)
            + b"".join(struct.pack("<BI", fl, eid) for fl, eid in kept_ents)
            + struct.pack("<I", nk)
            + b"".join(struct.pack("<HI", fl, sid) for fl, sid in kept_shapes)
            + struct.pack("<I", len(code)) + bytes(code)
            + struct.pack("<4f", ox, oy, oz, sc)
        )
        new_blob = bytearray(blob[:p0] + new_mid + blob[m_end:])
        nl = struct.unpack_from("<I", new_blob, 8)[0]
        struct.pack_into("<I", new_blob, 4, len(new_blob) - nl - 13)
        row[1] = new_blob

    return removed_carriers, pruned


# ---------------------------------------------------------------------------------- geometry encoding --

def vertex_frames(V, Tr, UV):
    """Area-weighted vertex normals, orthogonal tangents, and bitangent handedness (+1/-1)."""
    n = np.zeros_like(V)
    t = np.zeros_like(V)
    b = np.zeros_like(V)
    p0, p1, p2 = V[Tr[:, 0]], V[Tr[:, 1]], V[Tr[:, 2]]
    fn = np.cross(p1 - p0, p2 - p0)
    for k in range(3):
        np.add.at(n, Tr[:, k], fn)
    e1, e2 = p1 - p0, p2 - p0
    d1, d2 = UV[Tr[:, 1]] - UV[Tr[:, 0]], UV[Tr[:, 2]] - UV[Tr[:, 0]]
    r = d1[:, 0] * d2[:, 1] - d2[:, 0] * d1[:, 1]
    r = np.where(np.abs(r) < 1e-12, 1e-12, r)
    ft = (e1 * d2[:, 1:2] - e2 * d1[:, 1:2]) / r[:, None]
    fb = (e2 * d1[:, 0:1] - e1 * d2[:, 0:1]) / r[:, None]
    for k in range(3):
        np.add.at(t, Tr[:, k], ft)
        np.add.at(b, Tr[:, k], fb)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    t -= n * (t * n).sum(1, keepdims=True)
    bad = np.linalg.norm(t, axis=1) < 1e-9
    t[bad] = np.cross(n[bad], [0.0, 0.0, 1.0]) + np.cross(n[bad], [1.0, 0.0, 0.0]) * 1e-3
    t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-12)
    hand = np.where((np.cross(n, t) * b).sum(1) < 0, -1, 1)
    return n, t, hand


def _ubyte(v):
    return np.clip(np.round(v * 127.0 + 127.0), 0, 255).astype(np.uint8)


def vertex_buffer(V, N, Tn, hand, UV):
    """Encode AC2 VertexFormat 3 (24-byte stride) vertex buffer."""
    m = float(np.abs(V).max()) if len(V) else 0.0
    W = max(1, int(np.ceil(m * 262136.0 / 32767.0)) + 1)
    q = np.clip(np.round(V * 262136.0 / W), -32767, 32767).astype(np.int64)
    uv_clamped = np.clip(UV, -15.999, 15.999)
    out = np.zeros((len(V), 24), np.uint8)
    pos = np.zeros((len(V), 4), "<i2")
    pos[:, :3] = q
    pos[:, 3] = W * hand
    out[:, 0:8] = pos.view(np.uint8).reshape(-1, 8)
    out[:, 8:11] = _ubyte(N)
    out[:, 11] = 255
    out[:, 12:15] = _ubyte(Tn)
    out[:, 15] = 255
    out[:, 16:20] = 255
    uv = np.round(uv_clamped * 32767.0 / 16.0).astype("<i2")
    out[:, 20:24] = uv.view(np.uint8).reshape(-1, 4)
    return out.tobytes(), W


def regroup(V, Tr, UV, N, Tn, hand, tri_mat):
    """Group vertices & triangles by material so each StandardPrimitive covers a disjoint vertex span."""
    outs = [[] for _ in range(5)]
    tris, groups, present = [], [], []
    base = 0
    for mtl in sorted(set(tri_mat.tolist())):
        T_ = Tr[tri_mat == mtl]
        used = np.unique(T_)
        remap = {int(v): k for k, v in enumerate(used)}
        for o, a in zip(outs, (V, UV, N, Tn, hand)):
            o.append(a[used])
        tris.append(np.vectorize(remap.get)(T_) + base)
        groups.append((base, len(used), 3 * sum(len(x) for x in tris[:-1]), len(T_)))
        present.append(mtl)
        base += len(used)
    cat = [np.concatenate(o) for o in outs]
    return cat[0], np.concatenate(tris), cat[1], cat[2], cat[3], cat[4], groups, present


def fit_uv(V, Tr, UV, N, Tn, hand, groups):
    """Keep all UVs within (-16, +16) for AC2 SHORT2 UV encoding by integer-shifting groups/triangles."""
    if np.abs(UV).max() < 16.0:
        return V, Tr, UV, N, Tn, hand, groups
    out = [[] for _ in range(6)]
    new_groups, base, start = [], 0, 0
    for vs, vc, is_, t in groups:
        arrs = [a[vs:vs + vc].copy() for a in (V, UV, N, Tn, hand)]
        T_ = Tr[is_ // 3:is_ // 3 + t] - vs
        u = arrs[1]
        if np.abs(u).max() >= 16.0:
            sh = np.round(0.5 * (u.min(0) + u.max(0)))
            if np.abs(u - sh).max() < 16.0:
                arrs[1] = u - sh
            else:
                flat = T_.reshape(-1)
                arrs = [a[flat] for a in arrs]
                u3 = arrs[1].reshape(-1, 3, 2)
                u3 = u3 - np.floor(u3.mean(1, keepdims=True))
                arrs[1] = np.clip(u3.reshape(-1, 2), -15.99, 15.99)
                T_ = np.arange(len(flat), dtype=np.int64).reshape(-1, 3)
        for o, a in zip(out, arrs):
            o.append(a)
        out[5].append(T_ + base)
        n = len(arrs[0])
        new_groups.append((base, n, 3 * start, t))
        base += n
        start += t
    cat = [np.concatenate(o) for o in out[:5]]
    return cat[0], np.concatenate(out[5]), cat[1], cat[2], cat[3], cat[4], new_groups


def order_submeshes(groups, ib, mats, mtypes, shadow=True):
    """Order submeshes per AC2 loader 0x016C8B80: opaque ShadowCaster=1 first (merged in ShadowPrimitives[0]),
    then AlphaTest ShadowCaster=1 (one ShadowPrimitive each), then non-ShadowCaster / AlphaBlend."""
    mtypes = list(mtypes) if mtypes is not None else [0] * len(groups)
    scs = [0 if (not shadow or mt == 2) else 1 for mt in mtypes]
    order = sorted(
        range(len(groups)),
        key=lambda k: (0 if (scs[k] == 1 and mtypes[k] == 0) else 1 if (scs[k] == 1 and mtypes[k] == 1) else 2, k),
    )
    if order != list(range(len(groups))):
        if ib:
            new_groups, slices, pos = [], [], 0
            for k in order:
                vs, vc, is_, t = groups[k]
                slices.append(ib[2 * is_:2 * (is_ + 3 * t)])
                new_groups.append((vs, vc, pos, t))
                pos += 3 * t
            groups, ib = new_groups, b"".join(slices)
        else:
            groups = [groups[k] for k in order]
        mats = [mats[k] for k in order]
        mtypes = [mtypes[k] for k in order]
        scs = [scs[k] for k in order]
    shd_prims = []
    op = [g for g, sc, mt in zip(groups, scs, mtypes) if sc == 1 and mt == 0]
    if op:
        min_v = min(g[0] for g in op)
        max_v = max(g[0] + g[1] for g in op)
        shd_prims.append((min_v, max_v - min_v, 0, sum(g[3] for g in op)))
    for g, sc, mt in zip(groups, scs, mtypes):
        if sc == 1 and mt == 1:
            shd_prims.append(g)
    return groups, ib, mats, mtypes, scs, shd_prims


def build_mesh(tm, name, oid, vb, ib, nv, nt, groups, mats, mtypes, shadow=True):
    """Build an AC2 Mesh object from vfmt=3/stride=24 template `tm`."""
    b = _fields_at(tm)
    md = tm.find(ac2data.B_MESH_DATA)
    c1 = struct.unpack_from("<I", tm, md + 7)[0]
    p = md + 11 + 32 * c1
    c2 = struct.unpack_from("<I", tm, p)[0]
    p += 4 + 32 * c2
    p += 4 + struct.unpack_from("<I", tm, p)[0]
    p += 4 + struct.unpack_from("<I", tm, p)[0]
    p += 16
    n_inst = struct.unpack_from("<I", tm, p)[0]
    inst0 = tm[p + 4:p + 4 + 61]
    p += 4 + 61 * n_inst
    versions = tm[p:p + 8]
    p += 8
    n_mats = struct.unpack_from("<I", tm, p)[0]
    after = tm[p + 4 + 6 * n_mats:]

    groups, ib, mats, mtypes, scs, shd_prims = order_submeshes(groups, ib, mats, mtypes, shadow=shadow)

    def prim(vs, vc, is_, t):
        return struct.pack("<I", 0) + B_MESH_PRIM + struct.pack("<6I", vs, 0, vc, is_, t, 1)

    body = bytearray(tm[b:md])
    body += ac2data.B_MESH_DATA + bytes([0, 3, 24]) + struct.pack("<I", len(groups)) + b"".join(prim(*g) for g in groups)
    body += struct.pack("<I", len(shd_prims)) + b"".join(prim(*g) for g in shd_prims)
    body += struct.pack("<I", len(vb)) + vb + struct.pack("<I", len(ib)) + ib + bytes(16)
    body += struct.pack("<I", len(groups))
    for k, ((_vs, vc, _is, _t), mid, sc, mt) in enumerate(zip(groups, mats, scs, mtypes)):
        inst = bytearray(inst0)
        inst[8:12] = bytes([sc, 0, k, mt])
        struct.pack_into("<H", inst, 12, min(vc, 65535))
        struct.pack_into("<I", inst, 15, mid)
        body += inst
    body += versions
    body += struct.pack("<I", len(mats)) + b"".join(struct.pack("<HI", 1, mid) for mid in mats) + after
    return _header(ac2data.T_MESH, name, oid, bytes(body))


def build_shape(ts, name, oid, cv, ct):
    """Build an AC2 MeshShape object (Havok 6.5 MOPP) from template `ts`."""
    b = _fields_at(ts)
    p = b
    nv = struct.unpack_from("<I", ts, p)[0]; p += 4 + 12 * nv
    p += 4 + struct.unpack_from("<I", ts, p)[0] + 16
    p += 4 + 2 * struct.unpack_from("<I", ts, p)[0]
    p += 4 + struct.unpack_from("<I", ts, p)[0]
    rest = ts[p:len(ts) - 32]
    v32 = np.ascontiguousarray(cv.astype(np.float32))
    t64 = np.ascontiguousarray(ct.astype(np.int64))
    code, (ox, oy, oz, sc) = mopp.build(v32, t64)
    lo, hi = v32.min(0), v32.max(0)
    body = (
        struct.pack("<I", len(v32)) + v32.tobytes()
        + struct.pack("<I", len(code)) + bytes(code)
        + struct.pack("<4f", ox, oy, oz, sc)
        + struct.pack("<I", 3 * len(ct)) + ct.astype("<u2").tobytes()
        + struct.pack("<I", len(ct)) + bytes(len(ct))
        + rest + struct.pack("<8f", *lo, 1.0, *hi, 1.0)
    )
    return _header(ac2data.T_MESH_SHAPE, name, oid, body), len(code)


def write_guidance(blob, start, edges):
    """Rewrite an Entity's GuidanceSystem with `edges` [(a, b, n0, n1, subtype)] in local entity coordinates."""
    gs = blob.find(ac2data.B_GUIDANCE, start)
    n_old = struct.unpack_from("<I", blob, gs + 5)[0]
    p = gs + 9 + 37 * n_old
    npts = struct.unpack_from("<I", blob, p)[0]
    p += 4 + 2 * npts
    ef_end = p + 27
    pt = blob.find(templates.B_PARTITIONER, ef_end)
    q = pt + 4 + 2
    nl = struct.unpack_from("<I", blob, q)[0]
    q += 4 + 2 * nl + 24
    nn = struct.unpack_from("<I", blob, q)[0]
    node = blob[q + 4:q + 4 + 20] if nn else None
    end = q + 4 + 20 * nn

    pts, idx = [], {}
    kept_edges = []

    def point(v):
        k = tuple(np.round(np.asarray(v, np.float64) / 0.005).astype(np.int64) + 32768)
        if any(c < 0 or c > 65535 for c in k):
            return None
        if k not in idx:
            idx[k] = len(pts)
            pts.append(k)
        return idx[k]

    gos = bytearray()
    for a, b_, n0, n1, sub in edges:
        i0, i1 = point(a), point(b_)
        if i0 is None or i1 is None:
            continue
        nn0 = [int(np.clip(round(float(x) * 510), -510, 510)) for x in n0] + [0]
        nn1 = [int(np.clip(round(float(x) * 510), -510, 510)) for x in n1] + [0]
        gos += struct.pack("<I", 0) + ac2data.B_GUIDANCE_OBJ + struct.pack("<BIII", 1, int(sub), i0, i1)
        gos += struct.pack("<4h", *nn0) + struct.pack("<4h", *nn1)
        kept_edges.append(1)

    P = np.array(pts, dtype=np.int64).reshape(-1, 3)
    world = (P - 32768) * 0.005 if len(P) else np.zeros((1, 3))
    out = bytearray(blob[:gs + 5]) + struct.pack("<I", len(kept_edges)) + gos
    out += struct.pack("<I", P.size) + P.astype("<u2").tobytes()
    out += blob[p:pt + 4] + struct.pack("<H", 0) + struct.pack("<I", len(kept_edges))
    out += np.arange(len(kept_edges), dtype="<u2").tobytes() + struct.pack("<6f", *world.min(0), *world.max(0))
    if kept_edges:
        nd = bytearray(node if node is not None else struct.pack("<I", 0) + templates.B_PART_NODE + bytes(12))
        struct.pack_into("<HHI", nd, 12, 0, len(kept_edges), len(kept_edges))
        out += struct.pack("<I", 1) + nd
    else:
        out += struct.pack("<I", 0)
    out += blob[end:]
    return out


# ---------------------------------------------------------------------------------- texture encoding --

def _dxt1_fill(w, h, mips, rgb):
    r, g, b = rgb
    c = (round(r * 31 / 255) << 11) | (round(g * 63 / 255) << 5) | round(b * 31 / 255)
    block = struct.pack("<HHI", c, c, 0)
    out = bytearray()
    for k in range(mips):
        out += block * (max(1, (w >> k) // 4) * max(1, (h >> k) // 4))
    return bytes(out)


def _dds_rgba(path):
    if not path or not path.lower().endswith(".dds") or not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        d = f.read()
    if len(d) < 128:
        return None
    flags, _fourcc, bits = struct.unpack_from("<I4sI", d, 80)
    if not (flags & 0x40) or bits != 32:
        return None
    h, w = struct.unpack_from("<II", d, 12)
    masks = struct.unpack_from("<4I", d, 92)
    px = np.frombuffer(d[128:128 + 4 * w * h], "<u4").reshape(h, w)
    out = np.zeros((h, w, 4), np.uint8)
    for k, m in enumerate(masks):
        if m:
            sh = (m & -m).bit_length() - 1
            out[:, :, k] = (px & m) >> sh
        else:
            out[:, :, k] = 255
    W = max(4, 1 << (w - 1).bit_length())
    H = max(4, 1 << (h - 1).bit_length())
    if (W, H) != (w, h):
        out = np.clip(np.rint(ac3_materials.resize(out, W, H)), 0, 255).astype(np.uint8)
    return out


def _rgba_chain(rgba, pf):
    """(h, w, 4) power-of-two RGBA -> (w, h, mips, DXT chain down to 1 x 1); pf 5 = DXT5, otherwise DXT1."""
    h, w = rgba.shape[:2]
    levels = max(w, h).bit_length()
    chain = ac3_materials.mip_chain(rgba, 5 if pf == 5 else 3, levels)
    return w, h, levels, chain


def _alpha_is_cutout(al):
    lo, hi = (al < 64).mean(), (al > 192).mean()
    return lo > 0.02 and hi > 0.05 and (1.0 - lo - hi) < 0.25


def _encode_texture(path, label, have_alpha_t, have_blend_t, tex_fmt):
    """Encode an asset's diffuse texture -> (mtype 0|1|2, pf 3|4|5, w, h, mips, dxt_bytes)."""
    if not path or not os.path.exists(path):
        return 0, 3, 16, 16, 5, _dxt1_fill(16, 16, 5, (180, 180, 180))

    if path.lower().endswith(".dds"):
        rgba = _dds_rgba(path)
        if rgba is not None:
            al = rgba[:, :, 3].astype(np.float64)
            has_alpha = (al < 250).mean() > 0.002 and "_Multi" not in label
            if has_alpha and 5 in tex_fmt:
                is_decal = "_D_" in label or "Decal" in label
                is_at = bool(_AT_RE.search(label)) or "SpiderWeb" in label or "TrunkFuzz" in label
                if is_decal and not is_at and have_blend_t and not _alpha_is_cutout(al):
                    w, h, mips, px = _rgba_chain(rgba, 5)
                    return 2, 5, w, h, mips, px
                if have_alpha_t and (is_at or is_decal or _alpha_is_cutout(al)):
                    w, h, mips, px = _rgba_chain(rgba, 5)
                    return 1, 5, w, h, mips, px
            op = rgba.copy()
            op[:, :, 3] = 255
            w, h, mips, px = _rgba_chain(op, 3)
            return 0, 3, w, h, mips, px

        with open(path, "rb") as f:
            d = f.read()
        h, w = struct.unpack_from("<II", d, 12)
        mips = max(1, struct.unpack_from("<I", d, 28)[0])
        fourcc = d[84:88]
        if fourcc == b"DXT1":
            return 0, 3, w, h, mips, d[128:]
        if fourcc in (b"DXT3", b"DXT5"):
            pf = 5 if fourcc == b"DXT5" else 4
            if "_Multi" not in label and have_alpha_t and pf in tex_fmt:
                n = max(1, w // 4) * max(1, h // 4)
                B = np.frombuffer(d[128:128 + 16 * n], np.uint8).reshape(-1, 16)
                if fourcc == b"DXT3":
                    a = np.stack([B[:, :8] & 15, B[:, :8] >> 4], 2).reshape(-1).astype(np.float64) * 17.0
                else:
                    a0, a1 = B[:, 0].astype(np.float64), B[:, 1].astype(np.float64)
                    bits = np.unpackbits(B[:, 2:8], axis=1, bitorder="little").reshape(-1, 16, 3)
                    idx = bits[:, :, 0] | (bits[:, :, 1] << 1) | (bits[:, :, 2] << 2)
                    pal = np.zeros((len(B), 8))
                    pal[:, 0], pal[:, 1] = a0, a1
                    gt = a0 > a1
                    for i in range(2, 8):
                        alt = ((6 - i) * a0 + (i - 1) * a1) / 5.0 if i < 6 else np.full(len(B), 0.0 if i == 6 else 255.0)
                        pal[:, i] = np.where(gt, ((8 - i) * a0 + (i - 1) * a1) / 7.0, alt)
                    a = np.take_along_axis(pal, idx.astype(np.int64), axis=1).reshape(-1)
                if _alpha_is_cutout(a):
                    return 1, pf, w, h, mips, d[128:]
            B = np.frombuffer(d[128:], np.uint8).reshape(-1, 16)[:, 8:16].copy()
            c0 = B[:, 0].astype(np.uint16) | (B[:, 1].astype(np.uint16) << 8)
            c1 = B[:, 2].astype(np.uint16) | (B[:, 3].astype(np.uint16) << 8)
            sw = c0 <= c1
            B[sw, 0:2], B[sw, 2:4] = B[sw, 2:4].copy(), B[sw, 0:2].copy()
            B[sw, 4:8] ^= 0x55
            return 0, 3, w, h, mips, B.tobytes()

    from PIL import Image
    im = Image.open(path).convert("RGBA")
    arr = np.asarray(im, dtype=np.uint8)
    h0, w0 = arr.shape[:2]
    W = max(4, 1 << (w0 - 1).bit_length())
    H = max(4, 1 << (h0 - 1).bit_length())
    if (W, H) != (w0, h0):
        arr = np.clip(np.rint(ac3_materials.resize(arr, W, H)), 0, 255).astype(np.uint8)
    al = arr[:, :, 3].astype(np.float64)
    if "_Multi" not in label and have_alpha_t and 5 in tex_fmt and _alpha_is_cutout(al):
        w, h, mips, px = _rgba_chain(arr, 5)
        return 1, 5, w, h, mips, px
    op = arr.copy()
    op[:, :, 3] = 255
    w, h, mips, px = _rgba_chain(op, 3)
    return 0, 3, w, h, mips, px


def _add_texture_record(img, plain, tmpl_rec, new_id, new_name, pixels, dims):
    _links, data, first, _tail = plain[tmpl_rec]
    tobjs = list(templates.raw_objects(data, first))
    _oid, _n, kind, at, size, body = tobjs[0]
    o = bytes(data[at:at + size])
    f = body - at
    ctm = o.find(ac2data.B_COMPILED_TEX, f)
    if ctm < 0:
        raise RuntimeError(f"TextureMap template missing CompiledTextureMap marker in rec {tmpl_rec}")
    n = struct.unpack_from("<I", o, ctm + 4)[0]
    head, rest = bytearray(o[f:ctm + 4]), bytearray(o[ctm + 8 + n:])
    for buf, (ow, oh, om) in ((head, (0, 4, 24)), (rest, (8, 12, 20))):
        struct.pack_into("<I", buf, ow, dims[0])
        struct.pack_into("<I", buf, oh, dims[1])
        struct.pack_into("<I", buf, om, dims[2])
    obj = _header(kind, new_name, new_id, bytes(head) + struct.pack("<I", len(pixels)) + pixels + bytes(rest))
    table = struct.pack("<HIIHI", 1, new_id, len(obj), 0xFFFF, 0)
    payload = struct.pack("<I", 0) + datafile.compress(table + bytes(obj), first_chunk=len(table), pack=True)[4:]
    uids = {struct.unpack_from("<Q", sf.meta, 4)[0] for sf in img.files}
    uid = secrets.randbits(63)
    while uid in uids:
        uid = secrets.randbits(63)
    return forge_write.add_file(img, new_name, payload, uid, template_index=tmpl_rec, entry_key=new_id)


# -------------------------------------------------------------------------------------- asset loading --

def _chunks(V, Tr, budget):
    if len(np.unique(Tr)) <= budget:
        return [np.arange(len(Tr))]
    c = V[Tr].mean(1)
    ax = int(np.argmax(c.max(0) - c.min(0)))
    order = np.argsort(c[:, ax], kind="stable")
    out, cur, seen = [], [], set()
    for t in order:
        new = [v for v in Tr[t] if v not in seen]
        if len(seen) + len(new) > budget and cur:
            out.append(np.array(cur))
            cur, seen = [], set()
            new = list(Tr[t])
        cur.append(t)
        seen.update(new)
    if cur:
        out.append(np.array(cur))
    return out


def _generated_climb(folder, CV, CT, own_collision):
    import library
    v, t, keep = ac3_scenebuild.weld(CV, CT, keep_mask=True)
    if not len(t):
        return v, t, []
    ok = np.ones(len(t), bool)
    cm = library.load_colmats(folder) if own_collision else None
    if cm is not None:
        names, idx = cm[0], np.asarray(cm[1], np.int64).reshape(-1)
        if len(idx) == len(keep):
            idx = idx[keep]
            ok = np.array([
                not (names[i] or "").startswith(ac3_scenebuild.NOT_CLIMBABLE) if 0 <= i < len(names) else True
                for i in idx
            ], bool)
    if not ok.any():
        return v, t, []
    holds = climb.rows(v, t[ok])
    v2, t2, ok2 = v, t, ok
    if holds:
        bv, bt = climb.beams(holds)
        v2, t2 = np.vstack([v, bv]), np.vstack([t, bt + len(v)])
        ok2 = np.concatenate([ok, np.ones(len(bt), bool)])
    E = climb.ledges(v2, t2[ok2], min_len=0.2)
    if len(E) > LEDGE_BUDGET and holds:
        v2, t2 = v, t
        E = climb.ledges(v, t[ok], min_len=0.2)
    if len(E) > LEDGE_BUDGET:
        E = sorted(E, key=lambda e: -np.linalg.norm(np.asarray(e[1]) - e[0]))[:LEDGE_BUDGET]
    return v2, t2, [(a, b, n0, n1, 1) for a, b, n0, n1 in E]


def _load_asset_parts(folder, solid, climb_mode):
    """Load a Studio library asset folder -> list of AC2-ready parts (each <= 65,535 vertices)."""
    with open(os.path.join(folder, "scene.json"), encoding="utf-8") as f:
        sc = json.load(f)
    part = next(iter(sc["parts"].values()))
    A = np.load(os.path.join(folder, "arrays.npz"))
    V0 = A[part["verts"]].astype(np.float64)
    Tr0 = A[part["tris"]].astype(np.int64)
    UV0 = A[part["uv"]].astype(np.float64)
    tm0 = A[part["tri_mat"]].astype(np.int64)

    helper = [
        k for k, key in enumerate(part["materials"])
        if any(h in sc["materials"].get(key, {}).get("name", "") for h in HELPER_MATERIALS)
    ]
    if helper:
        keep = ~np.isin(tm0, helper)
        Tr0, tm0 = Tr0[keep], tm0[keep]
        if not len(Tr0):
            return []

    col = part.get("collision")
    own = isinstance(col, (list, tuple)) and len(col) > 0 and solid      # ("none": a native model without any)
    if own:
        CV0, CT0 = A[col[0]].astype(np.float64), A[col[1]].astype(np.int64)

    shift = np.array([
        -(V0[:, 0].min() + V0[:, 0].max()) / 2.0,
        -(V0[:, 1].min() + V0[:, 1].max()) / 2.0,
        -V0[:, 2].min(),
    ])
    V0 = V0 + shift
    if own:
        CV0 = CV0 + shift

    native = []
    cp = os.path.join(folder, "climb.npz")
    if solid and climb_mode == "native" and os.path.exists(cp):
        C = np.load(cp)
        if "a" in C.files:
            native = [
                (a + shift, b + shift, n0, n1, int(s))
                for a, b, n0, n1, s in zip(C["a"], C["b"], C["n0"], C["n1"], C["sub"])
            ]

    N0, Tn0, hand0 = vertex_frames(V0, Tr0, UV0)
    chunks = _chunks(V0, Tr0, PART_BUDGET)
    c = V0[Tr0].mean(1)
    ax = int(np.argmax(c.max(0) - c.min(0)))
    bounds = [(c[ch, ax].min(), c[ch, ax].max()) for ch in chunks]

    def in_chunk(x, k):
        lo_ = bounds[k][0] if k else -np.inf
        hi_ = bounds[k + 1][0] if k + 1 < len(bounds) else np.inf
        return (x >= lo_) & (x < hi_)

    parts = []
    for k, ch in enumerate(chunks):
        Tr, tri_mat = Tr0[ch], tm0[ch]
        V, Tr, UV, N, Tn, hand, groups, present = regroup(V0, Tr, UV0, N0, Tn0, hand0, tri_mat)
        V, Tr, UV, N, Tn, hand, groups = fit_uv(V, Tr, UV, N, Tn, hand, groups)
        if len(V) > 65535:
            raise ValueError(f"{part['name']}: chunk {k} still has {len(V)} vertices (>65,535)")
        vb, _W = vertex_buffer(V, N, Tn, hand, UV)
        ib = Tr.astype("<u2").tobytes()

        CV, CT, edges = V, Tr, []
        if solid:
            if own:
                if len(chunks) == 1:
                    CV, CT = CV0, CT0
                else:
                    CT_sub = CT0[in_chunk(CV0[CT0].mean(1)[:, ax], k)]
                    if len(CT_sub):
                        u = np.unique(CT_sub)
                        rm = np.full(len(CV0), -1, np.int64)
                        rm[u] = np.arange(len(u))
                        CV, CT = CV0[u], rm[CT_sub]
            if not len(CT):
                CV, CT = V, Tr
            if climb_mode == "native":
                if len(chunks) == 1:
                    edges = list(native)
                else:
                    edges = [e for e in native if in_chunk(0.5 * (e[0][ax] + e[1][ax]), k)]
            elif climb_mode in ("generated", "outside"):
                CV, CT, edges = _generated_climb(folder, CV, CT, own and len(chunks) == 1)

        keys = [part["materials"][m] for m in present]
        images = {}
        labels = {}
        for mk in keys:
            mdict = sc["materials"].get(mk, {})
            dfile = mdict.get("diffuse") or mdict.get("image") or ""
            images[mk] = os.path.join(folder, dfile) if dfile and not os.path.isabs(dfile) else dfile
            labels[mk] = _sanitize_name(mdict.get("name") or mk, "AC2_Mat")

        parts.append(dict(
            part_name=_sanitize_name(part["name"], "AC2_Prop"),
            V=V, Tr=Tr, vb=vb, ib=ib, groups=groups, keys=keys,
            images=images, labels=labels, shift=shift,
            CV=CV, CT=CT, edges=edges,
        ))
    return parts


def _even_size(M4):
    """The size of a matrix that resizes evenly; 1.0 for any other (it stays as it is)."""
    d = float(np.linalg.det(M4[:3, :3]))
    if not np.isfinite(d) or d <= 0:
        return 1.0
    s = d ** (1.0 / 3.0)
    if abs(s - 1.0) < 2e-3 or not np.allclose(M4[:3, :3] @ M4[:3, :3].T, np.eye(3) * s * s, atol=2e-3 * s * s):
        return 1.0
    return s


def _resize_part(a, size):
    """A part of _load_asset_parts at another size."""
    from . import acr
    a["vb"] = acr.scale_vertices(a["vb"], size)
    for k in ("V", "CV", "shift"):
        a[k] = a[k] * size
    a["edges"] = [(x * size, y * size, n0, n1, s) for x, y, n0, n1, s in a["edges"]]


# ------------------------------------------------------------------ cross-cell dependency closure (copies) --

def _collect_entity_deps(ent_blob, ent_body, src_by_id, src_data, src_links_map):
    """Collect transitive in-cell dependencies (LODSelector, Mesh, MeshShape, Material, TextureSet, CollisionMaterial)
    and external links referenced by a vanilla AC2 Entity so it can be duplicated into another cell cleanly."""
    dep_kinds = {
        ac2data.T_LOD_SELECTOR, ac2data.T_MESH, ac2data.T_MESH_SHAPE,
        ac2data.T_MATERIAL, ac2data.T_TEXTURE_SET, ac2data.T_COL_MAT,
    }
    deps = {}
    ext = {}
    queue = [(ent_blob, ent_body)]
    while queue:
        blob, b0 = queue.pop()
        for k in range(b0, len(blob) - 3):
            x = struct.unpack_from("<I", blob, k)[0]
            if x in src_links_map:
                ext[x] = src_links_map[x]
            if x in src_by_id and x not in deps:
                o = src_by_id[x]
                if o[2] in dep_kinds:
                    ob = bytes(src_data[o[3]:o[3] + o[4]])
                    deps[x] = [x, ob]
                    queue.append((ob, o[5] - o[3]))
    return deps, ext


# -------------------------------------------------------------------------------------- main build API --

def build(req, log=print, out_root=None, stock=None):
    """Build a modified AC2 .forge archive from a Reforged Studio edit request (`moves`, `removes`, `copies`, `places`)."""
    import library

    # stock(places, report) -> (places left to make, [copies]): the models of the map itself, as copies of their objects
    t0 = time.time()
    src = os.path.abspath(req["archive"])
    layout = ac2data.detect_layout(src) or "ac2"
    game_key = {"acb_sp": "ACB", "acr_sp": "ACR"}.get(layout, "AC2")
    mat_shift = 1 if layout in ("acb_sp", "acr_sp") else 0
    moves = list(req.get("moves") or [])
    removes = list(req.get("removes") or [])
    copies = list(req.get("copies") or [])
    places = list(req.get("places") or [])
    crowd = req.get("crowd")
    start, rebuild_nav = req.get("player_start"), bool(req.get("rebuild_nav"))     # (new Brotherhood maps)
    race_specs = [r for r in req.get("races") or [] if r.get("kind", "race") == "race"]
    kill_specs = [r for r in req.get("races") or [] if r.get("kind") == "kill"]     # (kills.py: the editor's missions)
    guard_specs = [g for g in req.get("guards") or [] if g.get("kind") not in ("group", "zone")]
    zone_specs = [g for g in req.get("guards") or [] if g.get("kind") == "zone"]       # (alert.py: restricted areas)
    people_specs = [dict(kind=g.get("type"), at=g.get("at"), facing=g.get("facing", 0))       # (factions.py's)
                    for g in req.get("guards") or [] if g.get("kind") == "group"]
    report, warnings = [], []

    for k, label in (("regions", "ground/navmesh regions"), ("sculpts", "ground sculpts"), ("routes", "crowd routes")):
        if req.get(k):
            warnings.append(f"{len(req[k])} {label} skipped (not supported on {game_key})")

    usable_places = []
    for pl in places:
        key = pl.get("key", "")
        if key.startswith(("blend:", "gp:", "ground:")):
            warnings.append(f"skipped AC3-only item {key[:32]}")
            continue
        usable_places.append(pl)

    if stock is not None and usable_places:
        usable_places, more = stock(usable_places)
        copies = copies + more

    if not moves and not removes and not copies and not usable_places and crowd is None and not start and not race_specs and not kill_specs             and not guard_specs and not people_specs and not zone_specs:
        raise ValueError(f"Nothing to build for {game_key}: move, copy, remove, or place at least one object first.")

    # Resolve library assets when placing
    folders = {}
    if usable_places:
        keys = list(dict.fromkeys(pl["key"] for pl in usable_places))
        log(f"{layout} build: preparing {len(keys)} library asset(s) for {len(usable_places)} placement(s)...")
        folders = library.ensure(keys, log=log)

    # Read source forge image and decompress records
    log(f"{layout} build: reading {os.path.basename(src)}...")
    img = forge_write.ArchiveImage.read(src)
    plain = {}
    for i, sf in enumerate(img.files):
        links, pay, tail = templates.split_links(bytes(sf.payload))
        if pay is None:
            continue
        try:
            d = datafile.decompress(pay)
            f0 = datafile.first_chunk_raw_size(pay)
            plain[i] = (links, d, f0, tail)
        except Exception:  # noqa: BLE001
            pass

    taken = templates.shared_ids(game_key, log=log)
    from . import acr, newmap
    new = newmap.base_of(img) if layout == "acb_sp" else None
    if crowd is not None or start or race_specs or kill_specs or guard_specs or people_specs or zone_specs:
        if new is None:
            raise ValueError("Civilian areas, races, guards, Ezio's start and rebuilt navigation are for new Studio "
                             "maps of Brotherhood.")
    if race_specs:
        from . import races
        race_specs = races.settings(race_specs)    # (what's wrong in them said at once)
    if kill_specs:
        from . import kills
        kill_specs = kills.settings(kill_specs)
    if guard_specs:
        from . import guards
        guard_specs = guards.settings(guard_specs)
    if people_specs:
        from . import factions
        people_specs = factions.settings(people_specs)
    if zone_specs:
        from . import alert
        zone_specs = alert.settings(zone_specs)
    world = None
    if layout == "acr_sp":
        world = acr.World(src, img, plain)
    if world is not None and not usable_places:    # (no new object: no template needed)
        info = dict.fromkeys(("solid_t", "vis_t", "opaque_t", "alpha_t", "blend_t", "tex_fmt", "cell_template_rec"))
        info.update(grid=world.grid(), extra_rows={}, ext_links={},
                    rec_of={templates.record_name(sf): i for i, sf in enumerate(img.files)})
    else:
        info = templates.discover_world(img, plain, taken, log=log, layout=layout,
                                        grid=world.grid() if world else newmap.GRID if new else None,
                                        lent=(lambda: acr.lent_templates(src, log, layout)) if world or new else None)
    grid = info["grid"]
    solid_t = info["solid_t"]
    vis_t = info["vis_t"]
    opaque_t = info["opaque_t"]
    alpha_t = info["alpha_t"]
    blend_t = info["blend_t"]
    tex_fmt = info["tex_fmt"]
    extra_rows = info["extra_rows"]
    ext_links = info["ext_links"]
    rec_of = info["rec_of"]

    # Fast fresh 32-bit ID allocator (avoids DataPC.forge IDs and any 4-byte pattern in the source archive)
    everything = b"".join(d for _, d, _, _ in plain.values())
    cand = [new << 16 | 0x1000 if new else 0x7AC40000]      # (a new map's own: two in the game must not share them)
    seen_hi = {}

    def excluded(hi):
        if hi not in seen_hi:
            pat = struct.pack("<H", hi)
            lows = set()
            k = everything.find(pat, 2)
            while k >= 0:
                lows.add(struct.unpack_from("<H", everything, k - 2)[0])
                k = everything.find(pat, k + 1)
            seen_hi[hi] = lows
        return seen_hi[hi]

    def fresh():
        while True:
            cand[0] += 1
            c_ = cand[0]
            if (c_ & 0xFFFF) != 0 and c_ not in taken and (c_ & 0xFFFF) not in excluded(c_ >> 16):
                return c_

    def cell_of_xy(x, y):
        if world is not None:
            return world.cell_at((x, y))
        ox, oy, cs, cols = grid
        cx = max(0, min(cols - 1, int(np.floor((x - ox) / cs))))
        cy = max(0, min(cols - 1, int(np.floor((y - oy) / cs))))
        return cy * cols + cx

    # Index all vanilla Entity / EntityGroup objects across CellNNNNN_DataBlock records for moves/removes/copies
    # Maps uid -> (rec_idx, cell_no, is_inline, parent_oid)
    vanilla_loc = {}
    if moves or removes or copies:
        wanted_v = (
            {_uid_u32(m["uid"]) for m in moves}
            | {_uid_u32(h) for h in removes}
            | {_uid_u32(c["uid"]) for c in copies}
        )
        max_l0 = grid[3] * grid[3]
        for ri, (_l, d, f0, _t) in plain.items():
            rn = templates.record_name(img.files[ri])
            mc = templates._CELL_RE.match(rn)
            if not mc:
                continue
            cno = int(mc.group(1))
            if cno >= max_l0 and world is None:
                continue
            for oid, _nm, kind, at, sz, body in templates.raw_objects(d, f0):
                if kind in (ac2data.T_ENTITY, ac2data.T_ENTITY_GROUP) and oid in wanted_v:
                    vanilla_loc.setdefault(oid, (ri, cno, False, oid))
                if kind == ac2data.T_ENTITY_GROUP:
                    eb = d[at:at + sz]
                    pos = body - at + mat_shift + 64
                    while True:
                        k = eb.find(ac2data.B_ENTITY, pos)
                        if k < 0:
                            break
                        if k >= 6 and eb[k - 6:k - 4] == ac2data.UID_MARK and k + 68 + mat_shift <= len(eb):
                            c_oid = struct.unpack_from("<I", eb, k - 4)[0]
                            if c_oid in wanted_v:
                                vanilla_loc.setdefault(c_oid, (ri, cno, True, oid))
                            pos = k + 68 + mat_shift
                            continue
                        pos = k + 4

    # Track per-cell edits (unified structure for moves, removes, copies, places, and merged physics carriers)
    # cell_edits[cell_no] = dict(moves={oid: matrix}, inline_moves={parent: {c_oid: matrix}},
    #                            removes=set(), inline_removes={parent: set()},
    #                            roots=[[rid, blob]], deps=[[did, blob]], links={x: kind})
    cell_edits = {}

    def edit_of(cell):
        return cell_edits.setdefault(cell, dict(
            moves={}, inline_moves={}, removes=set(), inline_removes={},
            roots=[], deps=[], links={},
        ))

    moved_out = []
    removed_out = []
    copied_out = []
    sizer = None

    if world is not None and removes:
        names = {oid: nm for _l, d, f0, _t in plain.values() for oid, nm, kind, *_r in templates.raw_objects(d, f0)
                 if kind == ac2data.T_ENTITY and oid in vanilla_loc}
        ids = {_uid_u32(h) for h in removes}
        by = acr.named_by(src, ids, [(d, f0) for _l, d, f0, _t in plain.values()])
        stay = {}
        while True:                                 # (named by another object that goes: all right, unless that one stays)
            more = {u: next(n for o, n in by[u] if o not in ids or o in stay) for u in by
                    if u not in stay and any(o not in ids or o in stay for o, _n in by[u])}
            if not more:
                break
            stay.update(more)
        for u, n in sorted(stay.items()):
            warnings.append(f"{names.get(u, f'0x{u:08X}')}: not removed ({n} refers to it)")
        removes = [h for h in removes if _uid_u32(h) not in stay]

    def from_world(ri, oid, parent):
        """(name, object, its fields' offset) of an Entity of a Revelations cell; a group's member as one of its own."""
        o = next(x for x in templates.raw_objects(plain[ri][1], plain[ri][2]) if x[0] == parent)
        blob = bytes(plain[ri][1][o[3]:o[3] + o[4]])
        b0 = o[5] - o[3]
        if oid == parent:
            return o[1], blob, b0
        return o[1], bytes(_header(ac2data.T_ENTITY, o[1], oid, acr.member_body(blob[b0 - 10:], oid)[10:])), b0

    def resized(ce_cell, blob, b0, size):
        """An Entity object at a size, what it needs queued in its cell."""
        nonlocal sizer
        if size == 1.0:
            return blob
        sizer = sizer or acr.Sizer(world, fresh)
        out, rows_ = sizer.entity(blob, b0, size)
        if sizer.partial:
            n_ = struct.unpack_from("<I", blob, 8)[0]
            warnings.append(f"{bytes(blob[12:12 + n_]).decode('latin-1')}: resized, but its lights and effects keep their size")
        ce = edit_of(ce_cell)
        for did, dep, dri in rows_:
            ce["deps"].append([did, dep])
            deps_, links_ = world.closure(dep, dri, ce_cell)
            ce["deps"].extend(deps_)
            for lx, lk in links_.items():
                ce["links"].setdefault(lx, lk)
        return out

    # 1. Queue moves
    for mv in moves:
        uid = _uid_u32(mv["uid"])
        loc = vanilla_loc.get(uid)
        if loc is None:
            warnings.append(f"move: entity {mv['uid']} not found in level-0 cells")
            continue
        _ri, cno, is_inline, parent_oid = loc
        if world is not None:
            nm_ = mv["uid"]
            try:
                nm_, blob, b0_ = from_world(_ri, uid, parent_oid)
                why = acr.plain_reason(acr.decode(blob[b0_ - 10:]))
                if why:
                    raise ValueError(why)
                matrix, size = acr.split_size(acr.matrix_of(blob[b0_ - 10:]), mv["matrix"])
                new = acr.edit_blob(blob, b0_, matrix)
                dst = cno if is_inline else world.cell_at(acr.center(bytes(new[b0_ - 10:])), cno)
                new = resized(dst, new, b0_, size)
            except (ValueError, np.linalg.LinAlgError, struct.error) as exc:
                warnings.append(f"{nm_}: left where it was ({exc})")
                continue
            if size != 1.0 and is_inline:
                edit_of(cno).setdefault("inline_bodies", {})[uid] = bytes(new[b0_ - 10:])
            elif size != 1.0 and dst == cno:
                edit_of(cno).setdefault("replaced", {})[uid] = new
                moved_out.append(dict(uid=uid, matrix=list(mv["matrix"]), cell=cno, inline=False))
                continue
            if dst != cno and not is_inline:        # (it goes to the cell it is now in, with what it needs there)
                edit_of(cno)["removes"].add(uid)
                deps_, links_ = world.closure(blob, _ri, dst)
                ce = edit_of(dst)
                ce["roots"].append([uid, new])
                ce["deps"].extend(deps_)
                for lx, lk in links_.items():
                    ce["links"].setdefault(lx, lk)
                moved_out.append(dict(uid=uid, matrix=list(mv["matrix"]), cell=dst, inline=False))
                continue
        ce = edit_of(cno)
        if is_inline:
            ce["inline_moves"].setdefault(parent_oid, {})[uid] = mv["matrix"]
        else:
            ce["moves"][uid] = mv["matrix"]
        moved_out.append(dict(uid=uid, matrix=list(mv["matrix"]), cell=cno, inline=is_inline))

    # 2. Queue removes
    for h in removes:
        uid = _uid_u32(h)
        loc = vanilla_loc.get(uid)
        if loc is None:
            warnings.append(f"remove: entity {h} not found in level-0 cells")
            continue
        _ri, cno, is_inline, parent_oid = loc
        ce = edit_of(cno)
        if is_inline:
            ce["inline_removes"].setdefault(parent_oid, set()).add(uid)
        else:
            ce["removes"].add(uid)
        removed_out.append(dict(uid=uid, cell=cno, inline=is_inline))

    # 3. Queue copies (duplicate vanilla AC2 Entity into its target cell)
    used_names = set()
    created_uids = []
    for ci_idx, cp in enumerate(copies):
        uid = _uid_u32(cp["uid"])
        loc = vanilla_loc.get(uid)
        if loc is None:
            warnings.append(f"copy: entity {cp['uid']} not found in level-0 cells")
            continue
        src_ri, src_cno, is_inline, _parent_oid = loc
        if is_inline and world is None:
            warnings.append(f"copy: inline EntityGroup member {cp['uid']} skipped (duplicate the parent group instead)")
            continue
        s_links, s_data, s_first, _s_tail = plain[src_ri]
        s_objs = list(templates.raw_objects(s_data, s_first))
        s_by_id = {o[0]: o for o in s_objs}
        src_o = s_by_id.get(uid)
        if world is not None:
            try:
                src_nm, src_blob, src_b0 = from_world(src_ri, uid, _parent_oid)
            except (ValueError, struct.error) as exc:
                warnings.append(f"copy of {cp.get('name', cp['uid'])}: left out ({exc})")
                continue
            src_o = (uid, src_nm)
        elif src_o is None or src_o[2] != ac2data.T_ENTITY:
            warnings.append(f"copy: {cp['uid']} is not a plain Entity")
            continue
        else:
            src_blob = bytes(s_data[src_o[3]:src_o[3] + src_o[4]])
            src_b0 = src_o[5] - src_o[3]
        if world is not None:
            cp_name = _sanitize_name(f"{src_o[1]}_copy{ci_idx:02d}", f"ACR_Copy_{ci_idx:02d}")
            while cp_name in used_names:
                cp_name += "x"
            used_names.add(cp_name)
            try:
                matrix, size = acr.split_size(acr.matrix_of(src_blob[src_b0 - 10:]), cp["matrix"])
                new_id, te = acr.clone(src_blob, src_b0, matrix, cp_name, fresh)
                dst_cell = world.cell_at(acr.center(bytes(te[12 + len(cp_name):])), src_cno)
                te = resized(dst_cell, te, 12 + len(cp_name) + 10, size)
            except (ValueError, np.linalg.LinAlgError, struct.error) as exc:
                warnings.append(f"copy of {src_o[1]}: left out ({exc})")
                continue
            ce = edit_of(dst_cell)
            ce["roots"].append([new_id, te])
            if dst_cell != src_cno:
                deps_, links_ = world.closure(src_blob, src_ri, dst_cell)
                ce["deps"].extend(deps_)
                for lx, lk in links_.items():
                    ce["links"].setdefault(lx, lk)
            created_uids.append(struct.pack("<I", new_id).hex())
            copied_out.append(dict(name=cp_name, uid=new_id, matrix=list(cp["matrix"]), cell=dst_cell))
            if ac2data.B_INERT not in src_blob:
                warnings.append(f"{src_o[1]}: no collision of its own")
            continue
        old_ids = templates._owned_component_ids(src_blob, src_b0, uid, set(s_by_id), taken)
        new_ids = [fresh() for _ in old_ids]
        te = src_blob
        for x, y in zip(old_ids, new_ids):
            te = te.replace(struct.pack("<I", x), struct.pack("<I", y))

        cp_name = _sanitize_name(f"{src_o[1]}_copy{ci_idx:02d}", f"AC2_Copy_{ci_idx:02d}")
        while cp_name in used_names:
            cp_name += "x"
        used_names.add(cp_name)
        nm_b = cp_name.encode("ascii")
        te = bytearray(te[:12]) + nm_b + te[12 + struct.unpack_from("<I", te, 8)[0]:]
        struct.pack_into("<I", te, 8, len(nm_b))
        b0 = 12 + len(nm_b) + 10
        te = _set_entity_matrix_and_flags(te, b0, cp["matrix"], clear_merged=True, layout=layout)
        struct.pack_into("<I", te, 4, len(te) - len(nm_b) - 13)

        M4 = np.asarray(cp["matrix"], dtype=np.float64).reshape(4, 4)
        dst_cell = cell_of_xy(float(M4[3, 0]), float(M4[3, 1]))
        ce = edit_of(dst_cell)
        ce["roots"].append([new_ids[0], te])
        if dst_cell != src_cno:
            n_sl = struct.unpack_from("<I", s_links, 0)[0]
            sl_map = dict(struct.unpack_from("<II", s_links, 4 + 8 * j) for j in range(n_sl))
            deps_map, ext_map = _collect_entity_deps(src_blob, src_b0, s_by_id, s_data, sl_map)
            for row_dep in deps_map.values():
                ce["deps"].append(row_dep)
            for lx, lk in ext_map.items():
                ce["links"].setdefault(lx, lk)
        created_uids.append(struct.pack("<I", new_ids[0]).hex())
        copied_out.append(dict(name=cp_name, uid=new_ids[0], matrix=list(cp["matrix"]), cell=dst_cell))

    if world is not None and not cell_edits and not usable_places:
        raise ValueError("Nothing left to build. " + "; ".join(warnings))

    # 4. Library placements (`places`) + optional/automatic per-cell static physics merging
    def dims_of(rec_idx):
        _, td, tf0, _ = plain[rec_idx]
        tf = list(templates.raw_objects(td, tf0))[0][5]
        return struct.unpack_from("<II", td, tf) + (struct.unpack_from("<I", td, tf + 24)[0],)

    new_maps, shared = [], {}
    mat_ids, mat_rows, mat_maps, mat_kind = {}, {}, {}, {}
    shared_geo = {}
    placed_out = []
    merged_carriers_out = []
    n_solid_bodies = 0
    merge_physics = False

    if usable_places:
        for suf, fk, rgb in (("_NormalMap", "normal", (128, 128, 255)), ("_SpecularMap", "spec", (60, 60, 60))):
            if fk in tex_fmt:
                tw, th, tm_ = dims_of(tex_fmt[fk])
                sid = fresh()
                _add_texture_record(img, plain, tex_fmt[fk], sid, "AC2Studio_Shared" + suf,
                                    _dxt1_fill(tw, th, tm_, rgb), (tw, th, tm_))
                shared[suf] = sid
                new_maps.append(sid)

        def get_material(a, mk):
            mkey = (a["images"].get(mk, ""), a["labels"].get(mk, mk))
            if mkey in mat_ids:
                return mat_ids[mkey], mat_kind[mkey]
            label = a["labels"][mk]
            mtype, pf, w, h, mips, px = _encode_texture(
                a["images"].get(mk, ""), label, alpha_t is not None, blend_t is not None, tex_fmt,
            )
            if mtype == 2 and blend_t is not None and pf in tex_fmt:
                tmpl = blend_t
                rk = tex_fmt[pf]
            elif mtype == 1 and alpha_t is not None and pf in tex_fmt:
                tmpl = alpha_t
                rk = tex_fmt[pf]
            else:
                mtype = 0
                tmpl = opaque_t
                rk = tex_fmt[3]

            did = fresh()
            _add_texture_record(img, plain, rk, did, label + "_DiffuseMap", px, (w, h, mips))
            new_maps.append(did)
            mat_new, set_new = fresh(), fresh()
            repl = {tmpl["id"]: mat_new, tmpl["set_id"]: set_new, tmpl["maps"]["_DiffuseMap"][0]: did}
            maps_used = [did]
            for suf in ("_NormalMap", "_SpecularMap"):
                if suf in tmpl["maps"] and suf in shared:
                    repl[tmpl["maps"][suf][0]] = shared[suf]
                    maps_used.append(shared[suf])

            def renum(b):
                for x, y in repl.items():
                    b = b.replace(struct.pack("<I", x), struct.pack("<I", y))
                return b

            mat_rows[mkey] = [
                [mat_new, _header(ac2data.T_MATERIAL, label, mat_new, renum(tmpl["bytes"][tmpl["fields"]:]))],
                [set_new, _header(ac2data.T_TEXTURE_SET, label + "_Set", set_new,
                                  renum(tmpl["set_bytes"][tmpl["set_fields"]:]))],
            ]
            mat_maps[mkey] = maps_used
            mat_kind[mkey] = mtype
            mat_ids[mkey] = mat_new
            return mat_new, mtype

        asset_cache = {}
        expanded = []
        for pi, pl in enumerate(usable_places):
            folder = folders[pl["key"]]
            solid = bool(pl.get("solid", True)) or (vis_t is None)
            climb_mode = library.climb_of(pl) if solid else "none"
            M4 = np.asarray(pl["matrix"], dtype=np.float64).reshape(4, 4).copy()
            size = _even_size(M4)               # (the games' matrices don't scale: the model is made that size)
            if size != 1.0:
                M4[:3, :3] /= size
            ckey = (folder, solid, climb_mode, round(size, 4))
            if ckey not in asset_cache:
                asset_cache[ckey] = _load_asset_parts(folder, solid, climb_mode)
                if size != 1.0:
                    for a in asset_cache[ckey]:
                        _resize_part(a, size)
            parts = asset_cache[ckey]
            if not parts:
                continue
            base_nm = _sanitize_name(pl.get("group") or parts[0]["part_name"], "AC2_Prop")
            for k, a in enumerate(parts):
                t_pos = M4[3, :3] - a["shift"] @ M4[:3, :3]
                cell = cell_of_xy(float(t_pos[0]), float(t_pos[1]))
                nm = f"{base_nm}_{pi:03d}" + (f"_p{k}" if len(parts) > 1 else "")
                while nm in used_names:
                    nm += "x"
                used_names.add(nm)
                expanded.append((pl, a, nm, solid, climb_mode, cell, M4, t_pos, (ckey, k)))

        n_solid_places = sum(1 for item in expanded if item[3])
        req_merge = req.get("merge_physics")
        merge_physics = (
            bool(vis_t is not None)
            and n_solid_places > 0
            and (bool(req_merge) if req_merge is not None else (n_solid_places >= MERGE_PHYSICS_THRESHOLD))
        )
        if merge_physics:
            log(f"ac2 build: per-cell static physics merging enabled ({n_solid_places} solid placements)")

        # Enforce 14-bit climbing edge budget per cell
        edge_sums = {}
        for _pl, a, _nm, solid, _cm, cell, _M4, _tpos, _gk in expanded:
            if solid and a["edges"]:
                edge_sums[cell] = edge_sums.get(cell, 0) + len(a["edges"])
        worst_edges = max(edge_sums.values()) if edge_sums else 0
        if worst_edges > CELL_EDGE_BUDGET:
            scale = CELL_EDGE_BUDGET / float(worst_edges)
            trimmed = set()
            for _pl, a, _nm, solid, _cm, _cell, _M4, _tpos, _gk in expanded:
                if not solid or not a["edges"] or id(a) in trimmed:
                    continue
                trimmed.add(id(a))
                keep = max(1, int(len(a["edges"]) * scale))
                a["edges"] = sorted(a["edges"], key=lambda e: -np.linalg.norm(np.asarray(e[1]) - e[0]))[:keep]
            warnings.append(f"climbing edges capped to {CELL_EDGE_BUDGET}/cell (was {worst_edges}, AC2 14-bit limit)")

        cell_col_acc = {}  # cell -> dict(verts=[], tris=[], v_count=0, edges=[])
        cell_geos_added = {}  # cell -> set(geo_key)
        cell_mkeys_added = {}  # cell -> set(mkey)

        for pl, a, nm, solid, _cm, cell, M4, t_pos, geo_key in expanded:
            raw_mats, mtypes, mkeys = [], [], []
            for mk in a["keys"]:
                mid, mt = get_material(a, mk)
                raw_mats.append(mid)
                mtypes.append(mt)
                mkeys.append((a["images"].get(mk, ""), a["labels"].get(mk, mk)))
            _, _, ordered_mats, _, _, _ = order_submeshes(a["groups"], b"", raw_mats, mtypes, shadow=True)

            # When merge_physics is active, individual placements become visual-only entities and their world-space
            # collision + climb edges are accumulated into the cell's merged static collision carrier!
            own_physics = solid and not merge_physics
            geo_slot = (geo_key, own_physics)
            if geo_slot not in shared_geo:
                mesh_id = fresh()
                mesh_b = build_mesh(
                    solid_t["mesh_bytes"], nm + "_LOD0", mesh_id, a["vb"], a["ib"],
                    len(a["V"]), len(a["Tr"]), a["groups"], raw_mats, mtypes, shadow=True,
                )
                dep_rows = [[mesh_id, mesh_b]]
                shape_id = None
                if own_physics:
                    shape_id = fresh()
                    shape_b, _clen = build_shape(solid_t["shape_bytes"], nm + "_Shape", shape_id, a["CV"], a["CT"])
                    dep_rows.append([shape_id, shape_b])
                shared_geo[geo_slot] = (mesh_id, shape_id, dep_rows)
            mesh_id, shape_id, dep_rows = shared_geo[geo_slot]

            if solid and merge_physics:
                acc = cell_col_acc.setdefault(cell, dict(verts=[], tris=[], v_count=0, edges=[]))
                rot = M4[:3, :3]
                wv = a["CV"] @ rot + t_pos
                acc["verts"].append(wv)
                acc["tris"].append(a["CT"] + acc["v_count"])
                acc["v_count"] += len(wv)
                for ea, eb, en0, en1, esub in a["edges"]:
                    rn0, rn1 = en0 @ rot, en1 @ rot
                    ln0, ln1 = float(np.linalg.norm(rn0)), float(np.linalg.norm(rn1))
                    if ln0 > 1e-6:
                        rn0 = rn0 / ln0
                    if ln1 > 1e-6:
                        rn1 = rn1 / ln1
                    acc["edges"].append((ea @ rot + t_pos, eb @ rot + t_pos, rn0, rn1, esub))

            src_t = solid_t if own_physics else vis_t
            ids = [fresh() for _ in src_t["old"]]
            te = bytearray(src_t["te0"])
            for x, y in zip(src_t["old"], ids):
                te = bytearray(bytes(te).replace(struct.pack("<I", x), struct.pack("<I", y)))
            te = bytearray(bytes(te).replace(struct.pack("<I", src_t["mesh"]), struct.pack("<I", mesh_id)))
            if own_physics:
                te = bytearray(bytes(te).replace(struct.pack("<I", solid_t["shape"]), struct.pack("<I", shape_id)))
                n_solid_bodies += 1

            nm_b = nm.encode("ascii")
            te = bytearray(te[:12]) + nm_b + te[12 + struct.unpack_from("<I", te, 8)[0]:]
            struct.pack_into("<I", te, 8, len(nm_b))
            body = 12 + len(nm_b) + 10

            m = list(struct.unpack_from("<16f", te, body + mat_shift))
            m[0:3], m[4:7], m[8:11] = list(M4[0, :3]), list(M4[1, :3]), list(M4[2, :3])
            m[12], m[13], m[14] = float(t_pos[0]), float(t_pos[1]), float(t_pos[2])
            m[3], m[7], m[11], m[15] = 0.0, 0.0, 0.0, 1.0
            struct.pack_into("<16f", te, body + mat_shift, *m)

            c = te.find(templates.B_COMP_MESH_INST, body)
            ncol = struct.unpack_from("<I", te, c + 10)[0]
            te = te[:c + 9] + b"\x00" + struct.pack("<I", 0) + te[c + 14 + ncol:]

            mi = te.find(templates.B_MAT_INFO, body) - 4
            n_mi = struct.unpack_from("<I", te, mi - 4)[0]
            el = bytes(te[mi:mi + 24])
            te = (
                te[:mi - 4] + struct.pack("<I", len(ordered_mats))
                + b"".join(el.replace(struct.pack("<I", src_t["mat"]), struct.pack("<I", x)) for x in ordered_mats)
                + te[mi + 24 * n_mi:]
            )

            bv = te.find(ac2data.B_BOUNDING_VOL, body)
            allp = np.vstack([a["V"], a["CV"]]) if own_physics else a["V"]
            allp = allp @ M4[:3, :3]                # (the game doesn't turn the box: it is the turned model's)
            struct.pack_into("<6f", te, bv + 4, *_bounding_box(allp))
            struct.pack_into("<H", te, bv - 10, 0xFFFF)

            if own_physics:
                _clear_is_merged(te, body, layout=layout)
                te = write_guidance(te, body, a["edges"])

            struct.pack_into("<I", te, 4, len(te) - len(nm_b) - 13)

            ce = edit_of(cell)
            ce["roots"].append([ids[0], te])
            if geo_slot not in cell_geos_added.setdefault(cell, set()):
                cell_geos_added[cell].add(geo_slot)
                ce["deps"].extend(dep_rows)
            for mk in mkeys:
                if mk not in cell_mkeys_added.setdefault(cell, set()):
                    cell_mkeys_added[cell].add(mk)
                    ce["deps"].extend(mat_rows[mk])
                    for tx in mat_maps[mk]:
                        ce["links"].setdefault(tx, 2)
            for ex, ek in ext_links.items():
                ce["links"].setdefault(ex, ek)

            created_uids.append(struct.pack("<I", ids[0]).hex())
            placed_out.append(dict(name=nm, matrix=m, solid=own_physics, cell=cell, uid=ids[0]))

        # Emit 1-2 static merged collision + climb carrier entities per cell when merge_physics is enabled
        if merge_physics and cell_col_acc:
            # Tiny 1-triangle dummy mesh (hidden via Visual enabled=0) shared by all merged collision carriers
            dummy_v = np.array([[0.0, 0.0, 0.0], [0.01, 0.0, 0.0], [0.0, 0.01, 0.0]], dtype=np.float64)
            dummy_t = np.array([[0, 1, 2]], dtype=np.int64)
            dummy_uv = np.zeros((3, 2), dtype=np.float64)
            dn, dt_, dh = vertex_frames(dummy_v, dummy_t, dummy_uv)
            dvb, _ = vertex_buffer(dummy_v, dn, dt_, dh, dummy_uv)
            dib = dummy_t.astype("<u2").tobytes()
            # Reuse first created material for dummy mesh so no extra material is needed
            first_mkey = next(iter(mat_ids))
            dummy_mat_id = mat_ids[first_mkey]
            dummy_mesh_id = fresh()
            dummy_mesh_b = build_mesh(
                solid_t["mesh_bytes"], "AC2_MergedCol_Dummy_LOD0", dummy_mesh_id, dvb, dib,
                3, 1, [(0, 3, 0, 1)], [dummy_mat_id], [0], shadow=False,
            )

            ox, oy, cs, cols = grid
            for cell, acc in sorted(cell_col_acc.items()):
                W_V = np.vstack(acc["verts"])
                W_T = np.vstack(acc["tris"])
                cx = ox + (cell % cols + 0.5) * cs
                cy = oy + (cell // cols + 0.5) * cs
                cz = float(W_V[:, 2].min())
                origin = np.array([cx, cy, cz], dtype=np.float64)
                LV = W_V - origin
                c_chunks = _chunks(LV, W_T, COL_MERGE_VERT_BUDGET)
                local_edges = [
                    (ea - origin, eb - origin, en0, en1, esub)
                    for ea, eb, en0, en1, esub in acc["edges"]
                ]
                ce = edit_of(cell)
                ce["deps"].append([dummy_mesh_id, dummy_mesh_b])
                if first_mkey not in cell_mkeys_added.setdefault(cell, set()):
                    cell_mkeys_added[cell].add(first_mkey)
                    ce["deps"].extend(mat_rows[first_mkey])
                    for tx in mat_maps[first_mkey]:
                        ce["links"].setdefault(tx, 2)

                for ck, ch in enumerate(c_chunks):
                    sub_t = W_T[ch]
                    used_v = np.unique(sub_t)
                    rm = np.full(len(LV), -1, np.int64)
                    rm[used_v] = np.arange(len(used_v))
                    cv, ct = LV[used_v], rm[sub_t]
                    sh_id = fresh()
                    cname = f"AC2_MergedCol_c{cell:05d}_{ck}"
                    sh_b, _ = build_shape(solid_t["shape_bytes"], cname + "_Shape", sh_id, cv, ct)
                    ce["deps"].append([sh_id, sh_b])

                    ids = [fresh() for _ in solid_t["old"]]
                    te = bytearray(solid_t["te0"])
                    for x, y in zip(solid_t["old"], ids):
                        te = bytearray(bytes(te).replace(struct.pack("<I", x), struct.pack("<I", y)))
                    te = bytearray(bytes(te).replace(struct.pack("<I", solid_t["mesh"]), struct.pack("<I", dummy_mesh_id)))
                    te = bytearray(bytes(te).replace(struct.pack("<I", solid_t["shape"]), struct.pack("<I", sh_id)))

                    nm_b = cname.encode("ascii")
                    te = bytearray(te[:12]) + nm_b + te[12 + struct.unpack_from("<I", te, 8)[0]:]
                    struct.pack_into("<I", te, 8, len(nm_b))
                    body = 12 + len(nm_b) + 10
                    mat_id_m = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, cx, cy, cz, 1.0]
                    struct.pack_into("<16f", te, body + mat_shift, *mat_id_m)

                    # Disable Visual rendering on collision carrier (pure invisible physics + climb!)
                    vp = te.find(ac2data.B_VISUAL, body)
                    if vp >= 0:
                        te[vp + 4] = 0

                    c = te.find(templates.B_COMP_MESH_INST, body)
                    ncol = struct.unpack_from("<I", te, c + 10)[0]
                    te = te[:c + 9] + b"\x00" + struct.pack("<I", 0) + te[c + 14 + ncol:]
                    mi = te.find(templates.B_MAT_INFO, body) - 4
                    n_mi = struct.unpack_from("<I", te, mi - 4)[0]
                    el = bytes(te[mi:mi + 24])
                    te = (
                        te[:mi - 4] + struct.pack("<I", 1)
                        + el.replace(struct.pack("<I", solid_t["mat"]), struct.pack("<I", dummy_mat_id))
                        + te[mi + 24 * n_mi:]
                    )
                    bv = te.find(ac2data.B_BOUNDING_VOL, body)
                    struct.pack_into("<6f", te, bv + 4, *_bounding_box(cv))
                    struct.pack_into("<H", te, bv - 10, 0xFFFF)
                    _clear_is_merged(te, body, layout=layout)
                    te = write_guidance(te, body, local_edges if ck == 0 else [])
                    struct.pack_into("<I", te, 4, len(te) - len(nm_b) - 13)

                    ce["roots"].append([ids[0], te])
                    n_solid_bodies += 1
                    merged_carriers_out.append(dict(name=cname, uid=ids[0], shape_id=sh_id, cell=cell,
                                                    tris=len(ct), matrix=mat_id_m))

    # Helper to create a new CellNNNNN_DataBlock when placing/copying into an unpopulated cell
    def make_cell(cell):
        ti = info["cell_template_rec"]
        _l, t_data, t_first, _t = plain[ti]
        t_objs = list(templates.raw_objects(t_data, t_first))
        g_o = t_objs[0]
        amb_o = next((o for o in t_objs if o[2] == templates.T_AMBIENT_GRID), None)

        key_t = templates.record_key(img.files[ti])
        gb = bytearray(t_data[g_o[3]:g_o[3] + g_o[4]])
        gf = g_o[5] - g_o[3]
        n_old_gl = struct.unpack_from("<I", gb, gf)[0]
        end_old_gl = gf + 4 + 6 * n_old_gl
        _old_idx, t_cell = struct.unpack_from("<II", gb, end_old_gl)
        key = key_t - t_cell + cell
        struct.pack_into("<I", gb, gf - 8, key)

        if amb_o is not None:
            amb_id = fresh()
            ab = bytearray(t_data[amb_o[3]:amb_o[3] + amb_o[4]])
            af = amb_o[5] - amb_o[3]
            struct.pack_into("<I", ab, af - 8, amb_id)
            x0_ = grid[0] + grid[2] * (cell % grid[3])
            y0_ = grid[1] + grid[2] * (cell // grid[3])
            struct.pack_into("<3f", ab, af + 8, x0_, y0_, -10.0)
            struct.pack_into("<3f", ab, af + 20, x0_ + grid[2], y0_ + grid[2], 200.0)
            gb = gb[:gf] + struct.pack("<IHI", 1, 1, amb_id) + struct.pack("<II", 0, cell) + gb[end_old_gl + 8:]
            gnl = struct.unpack_from("<I", gb, 8)[0]
            struct.pack_into("<I", gb, 4, len(gb) - gnl - 13)
            new_rows = [[key, bytes(gb)], [amb_id, bytes(ab)]]
        else:
            gb = gb[:gf] + struct.pack("<I", 0) + struct.pack("<II", 0, cell) + gb[end_old_gl + 8:]
            gnl = struct.unpack_from("<I", gb, 8)[0]
            struct.pack_into("<I", gb, 4, len(gb) - gnl - 13)
            new_rows = [[key, bytes(gb)]]

        n_t = struct.unpack_from("<H", t_data, 0)[0]
        ft_off = 2 + 10 * n_t
        ft_len = struct.unpack_from("<I", t_data, ft_off)[0] if ft_off + 4 <= t_first else 0
        ft_slice = t_data[ft_off:ft_off + 4 + ft_len] if ft_off + 4 + ft_len <= t_first else struct.pack("<I", 0)
        table = (
            struct.pack("<H", len(new_rows))
            + b"".join(struct.pack("<IIH", r[0], len(r[1]), 0xFFFF) for r in new_rows)
            + ft_slice
        )
        blob = b"".join(r[1] for r in new_rows)
        payload = struct.pack("<I", 0) + datafile.compress(table + blob, first_chunk=len(table), pack=True)[4:]
        uids = {struct.unpack_from("<Q", f_.meta, 4)[0] for f_ in img.files}
        uid = secrets.randbits(63)
        while uid in uids:
            uid = secrets.randbits(63)
        cname = f"Cell{cell:05d}_DataBlock"
        ri = forge_write.add_file(img, cname, payload, uid, template_index=ti, entry_key=key)
        rec_of[cname] = ri
        plain[ri] = (struct.pack("<I", 0), table + blob, len(table), b"")
        log(f"ac2 build: created {cname} (key 0x{key:08X})")

    # 5. Apply all queued edits per cell
    cells_created = 0
    total_unmerged = 0
    max_cell_objs = 0
    max_cell_mib = 0.0

    for cell, ce in sorted(cell_edits.items()):
        rname = f"Cell{cell:05d}_DataBlock"
        if rname not in rec_of:
            make_cell(cell)
            cells_created += 1
        ri = rec_of[rname]
        c_links, c_data, c_first, c_tail = plain[ri]
        c_objs = list(templates.raw_objects(c_data, c_first))
        rows = [[o[0], bytearray(c_data[o[3]:o[3] + o[4]])] for o in c_objs]

        # Apply moves and inline moves/removes on existing rows
        unmerge_uids = set(ce["removes"]) | set(ce["moves"]) | set(ce.get("replaced", ()))
        emptied = set()
        for row in rows:
            oid = row[0]
            if oid in ce.get("replaced", ()):
                row[1] = bytearray(ce["replaced"][oid])
            if world is not None:
                imoves, irems = ce["inline_moves"].get(oid, {}), ce["inline_removes"].get(oid, set())
                if imoves or irems:
                    eb = acr.edit_group(bytes(row[1]), _fields_at(row[1]), imoves, irems, ce.get("inline_bodies"))
                    unmerge_uids |= set(imoves) | set(irems)
                    if eb is None:          # (its last object: the group goes too)
                        emptied.add(oid)
                    else:
                        row[1] = eb
                if oid in ce["moves"]:
                    row[1] = _set_entity_matrix_and_flags(row[1], _fields_at(row[1]), ce["moves"][oid], clear_merged=True, layout=layout)
                continue
            if oid in ce["moves"]:
                row[1] = _set_entity_matrix_and_flags(row[1], _fields_at(row[1]), ce["moves"][oid], clear_merged=True, layout=layout)
            if oid in ce["inline_moves"] or oid in ce["inline_removes"]:
                eb = bytearray(row[1])
                b0 = _fields_at(eb)
                pos = b0 + mat_shift + 64
                imoves = ce["inline_moves"].get(oid, {})
                irems = ce["inline_removes"].get(oid, set())
                while True:
                    k = eb.find(ac2data.B_ENTITY, pos)
                    if k < 0:
                        break
                    if k >= 6 and eb[k - 6:k - 4] == ac2data.UID_MARK and k + 68 + mat_shift <= len(eb):
                        c_oid = struct.unpack_from("<I", eb, k - 4)[0]
                        if c_oid in imoves:
                            M4 = np.asarray(imoves[c_oid], dtype=np.float64).reshape(4, 4)
                            m = list(struct.unpack_from("<16f", eb, k + 4 + mat_shift))
                            nxt = eb.find(ac2data.B_ENTITY, k + 68 + mat_shift)
                            while nxt >= 0 and eb[nxt - 6:nxt - 4] != ac2data.UID_MARK:
                                nxt = eb.find(ac2data.B_ENTITY, nxt + 4)
                            # (after the last child comes the group's own box: not told apart, left alone)
                            if nxt >= 0:
                                _turn_box(eb, k, nxt, m, M4)
                            m[0:3], m[4:7], m[8:11] = list(M4[0, :3]), list(M4[1, :3]), list(M4[2, :3])
                            m[12], m[13], m[14] = float(M4[3, 0]), float(M4[3, 1]), float(M4[3, 2])
                            struct.pack_into("<16f", eb, k + 4 + mat_shift, *m)
                            unmerge_uids.add(c_oid)
                        elif c_oid in irems:
                            # Hide inline EntityGroup child cleanly (disable Visual + drop below world)
                            struct.pack_into("<f", eb, k + 4 + mat_shift + 56, -500.0)
                            vp = eb.find(ac2data.B_VISUAL, k + 68 + mat_shift)
                            if vp >= 0:
                                eb[vp + 4] = 0
                            unmerge_uids.add(c_oid)
                        pos = k + 68 + mat_shift
                        continue
                    pos = k + 4
                row[1] = eb

        # Prune any moved/removed entities out of this cell's MultiInertComponent (rebuilding its MOPP)
        empty_carriers, n_pruned = _prune_multi_inert(rows, unmerge_uids, layout=layout)
        total_unmerged += n_pruned
        drop_roots = set(ce["removes"]) | empty_carriers | emptied

        # Update GridCellDataBlock (remove dropped roots, then insert new roots in sorted order)
        g_body = _fields_at(rows[0][1])
        ob = rows[0][1]
        n = struct.unpack_from("<I", ob, g_body)[0]
        gl = [struct.unpack_from("<HI", ob, g_body + 4 + 6 * k) for k in range(n)]
        end = g_body + 4 + 6 * n
        idx, cell_no = struct.unpack_from("<II", ob, end)

        if drop_roots:
            new_gl = []
            removed_before_idx = 0
            for k, (fl, gid) in enumerate(gl):
                if gid in drop_roots:
                    if k < idx:
                        removed_before_idx += 1
                else:
                    new_gl.append((fl, gid))
            gl = new_gl
            idx = max(0, idx - removed_before_idx)
            rows = [rows[0]] + [r for r in rows[1:] if r[0] not in drop_roots]

        heads = [x for _, x in gl[:idx]]
        is_sorted = (heads == sorted(heads))
        for rid, rb in sorted(ce["roots"]):
            k = bisect.bisect(heads, rid) if is_sorted else len(heads)
            heads.insert(k, rid)
            gl.insert(k, (1, rid))
            rows.insert(1 + k, [rid, rb])
            idx += 1

        gnl = struct.unpack_from("<I", ob, 8)[0]
        ob = (
            ob[:g_body] + struct.pack("<I", len(gl))
            + b"".join(struct.pack("<HI", x, y) for x, y in gl)
            + struct.pack("<II", idx, cell_no) + ob[end + 8:]
        )
        struct.pack_into("<I", ob, 4, len(ob) - gnl - 13)
        rows[0][1] = ob

        have = {r[0] for r in rows}
        for dep in ce["deps"]:
            if dep[0] not in have:
                rows.append(dep)
                have.add(dep[0])
        if usable_places or ce["deps"]:
            for x, erow in extra_rows.items():
                if x not in have:
                    rows.append(erow)
                    have.add(x)

        nl_ = struct.unpack_from("<I", c_links, 0)[0]
        L = dict(struct.unpack_from("<II", c_links, 4 + 8 * j) for j in range(nl_))
        for lx, lk in ce["links"].items():
            L.setdefault(lx, lk)
        L_sorted = sorted(L.items())
        new_links = struct.pack("<I", len(L_sorted)) + b"".join(struct.pack("<II", x, y) for x, y in L_sorted)

        n_obj = struct.unpack_from("<H", c_data, 0)[0]
        # Revelations: an object's load filter (it exists in some missions only) stays.
        filt = {}
        if world is not None:
            for k in range(n_obj):
                fo, _fs, ff = struct.unpack_from("<IIH", c_data, 2 + 10 * k)
                filt[fo] = ff
        if len(rows) >= 65536:
            raise ValueError(f"{rname}: object count {len(rows)} exceeds 16-bit table limit")
        ft_off = 2 + 10 * n_obj
        ft_len = struct.unpack_from("<I", c_data, ft_off)[0] if ft_off + 4 <= c_first else 0
        ft_slice = c_data[ft_off:ft_off + 4 + ft_len] if ft_off + 4 + ft_len <= c_first else struct.pack("<I", 0)
        table = (
            struct.pack("<H", len(rows))
            + b"".join(struct.pack("<IIH", r[0], len(r[1]), filt.get(r[0], 0xFFFF)) for r in rows)
            + ft_slice
        )
        blob = b"".join(bytes(r[1]) for r in rows)
        raw_cell_mib = (len(table) + len(blob)) / (1024 * 1024)
        max_cell_objs = max(max_cell_objs, len(rows))
        max_cell_mib = max(max_cell_mib, raw_cell_mib)
        if templates.is_anvil_stamp(c_tail):
            c_tail = b""
        forge_write.set_payload(
            img, ri, new_links + datafile.compress(table + blob, first_chunk=len(table), pack=True)[4:] + c_tail,
        )

    if crowd is not None or start or guard_specs or people_specs or kill_specs:
        from . import crowds
    if start:
        start = [float(start[0]), float(start[1]), float(start[2]) + 0.15]      # (on the ground, not through it)
        newmap.set_player_start(img, start)
        report.append("Ezio starts at {:.1f}, {:.1f}, {:.1f}".format(*start))
        if not crowds.solid_below(img, start):
            warnings.append("nothing solid under Ezio's start: the game starts with a fall")
    standing = []                                # (where guards, targets and groups stand: navigation kept under them)
    for g in guard_specs:
        if g["kind"] == "post":
            standing.append(g["at"])
        else:                                    # (a patrol: along its path)
            for p0, p1 in zip(g["points"], g["points"][1:]):
                steps = max(1, int(math.dist(p0, p1) // 4))
                standing += [[p0[k] + (p1[k] - p0[k]) * t / steps for k in range(3)] for t in range(steps)]
            standing.append(g["points"][-1])
    standing += [g["at"] for g in people_specs] + [p for k in kill_specs for t in k["targets"] for p in [t["at"], *t["path"]]]
    crowd_cells = set()
    if crowd is not None:
        crowd = crowds.settings(crowd)           # (apply fits their routes to the ground; verify reads those back)
        crowd_cells = {c for z in crowd if z.rebuild or rebuild_nav for c in z.cells()}
        from . import ac2install
        empty = ac2install.original_of(os.path.basename(src), game_key)      # (the map before any build)
        empty = forge_write.ArchiveImage.read(empty) if os.path.exists(empty) and not os.path.samefile(empty, src) else None
        segments = crowds.apply(img, new, crowd, taken, log=log, rebuild_all=rebuild_nav, notes=report, pristine=empty,
                                keep=standing)
        report.append(f"crowd: {segments} linked route segments" + (", navigation rebuilt" if rebuild_nav else ""))

    mission_gates = []                          # (what makes the missions exclusive: races.exclusive, handoff §47)
    mcp = races.Copier(img, new, taken) if (race_specs or kill_specs) else None
    if race_specs:
        races.apply(img, new, race_specs, taken, log=log, cp=mcp, gates=mission_gates, commit=False)
    native_missions = []                        # (kills of the game's own: DataPC.forge's, at install - natives.py)
    if kill_specs:
        kills.apply(img, new, kill_specs, taken, log=log, natives_out=native_missions, cp=mcp, gates=mission_gates,
                    commit=False)
    if mission_gates:
        races.exclusive(mission_gates, log=log)
    if mcp is not None:
        mcp.commit(log, "")
    if guard_specs:
        guards.apply(img, new, guard_specs, taken, log=log)
    if people_specs:
        factions.apply(img, new, people_specs, taken, log=log)
    if zone_specs:
        alert.apply(img, new, zone_specs, taken, log=log)
    nav_cells = crowds.renavigate(img, new, crowds.cells_of(standing) - crowd_cells, standing, taken, log=log)         if standing else set()

    # AC2 engine safety warnings
    if max_cell_objs > CELL_OBJ_WARN:
        warnings.append(f"largest cell has {max_cell_objs} objects (AC2 safe ceiling ~10,000)")
    if max_cell_mib > CELL_MIB_WARN:
        warnings.append(f"largest cell is {max_cell_mib:.1f} MiB decompressed (AC2 tested safe up to ~74 MiB)")
    if n_solid_bodies > RIGID_BODY_CAP:
        warnings.append(f"{n_solid_bodies} new solid rigid bodies exceed AC2's 14-bit hkpRigidBody cap (16,383)")
    if len(placed_out) > 1500:
        warnings.append("large placement count: keep AC2DrawDistance installed (DrawListMultiplier >= 8)")

    root = out_root or os.path.join(WORK, "edits")
    stem = os.path.splitext(os.path.basename(src))[0]
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join(root, f"{layout}_{stem}_{stamp}")
    os.makedirs(out_dir, exist_ok=True)
    dest = os.path.join(out_dir, os.path.basename(src))
    log(f"{layout} build: writing {dest}...")
    forge_write.write(dest, img)
    if crowd is not None:
        report.append(crowds.verify(dest, crowd))
    if race_specs:
        report.append(races.verify(dest, race_specs))
    if kill_specs:
        report.append(kills.verify(dest, kill_specs))
    if new is not None:
        from . import crowds as _crowds, natives
        natives.write_side(dest, new, _crowds.uid(newmap._Worlds().read(dest).obj), native_missions)
        if native_missions:
            report.append(f"missions of the game: {len(native_missions)} (DataPC.forge is made again when installed)")
    if guard_specs:
        report.append(guards.verify(dest, guard_specs))
    if people_specs:
        report.append(factions.verify(dest, people_specs))
    if nav_cells:
        report.append(crowds.verify_navigation(dest, nav_cells))
    if zone_specs:
        report.append(alert.verify(dest, zone_specs))
    if start and max(abs(a - b) for a, b in zip(newmap.player_start(dest), start)) > 1e-3:
        raise ValueError("Ezio's start does not read back.")

    dt = time.time() - t0
    parts_summary = []
    if moved_out:
        parts_summary.append(f"{len(moved_out)} moved")
    if removed_out:
        parts_summary.append(f"{len(removed_out)} removed")
    if copied_out:
        parts_summary.append(f"{len(copied_out)} copied")
    if placed_out:
        parts_summary.append(f"{len(placed_out)} placed")
    if parts_summary:
        report.append(
            f"{game_key} build: {', '.join(parts_summary)} across {len(cell_edits)} cell(s)"
            + (f" ({cells_created} new)" if cells_created else "")
            + (f"; {total_unmerged} un-merged from MultiInertComponent" if total_unmerged else "")
        )
    if merged_carriers_out:
        report.append(
            f"static physics merged: {len(merged_carriers_out)} carrier rigid body(ies) "
            f"({sum(c['tris'] for c in merged_carriers_out):,} collision tris) replacing {len(placed_out)} individual bodies"
        )
    report.append(
        f"limits: max cell {max_cell_objs} objects / {max_cell_mib:.1f} MiB, {n_solid_bodies} new rigid bodies; "
        f"output {os.path.getsize(dest) / 1e6:.1f} MB in {dt:.1f} s"
    )

    new_shapes = {v[1] for v in shared_geo.values() if v[1] is not None} | {c["shape_id"] for c in merged_carriers_out}
    return dict(
        dest=dest, report=report, warnings=warnings, created=created_uids,
        placed=placed_out, added=[p["name"] for p in placed_out] + [c["name"] for c in copied_out],
        _new_mats=set(mat_ids.values()),
        _new_shapes=new_shapes,
        _ac2_moves=moved_out,
        _ac2_removes=removed_out,
        _ac2_copies=copied_out,
        _ac2_carriers=merged_carriers_out,
        _carry=None, _moved=set(), _riders=None, _dropped=None, _plugs=None,
    )


def verify(dest, placed, log=print, new_mats=None, new_shapes=None,
           moves=None, removes=None, copies=None, carriers=None, layout=None):
    """Read-back verification of a built AC2 / ACB SP .forge archive -> (ok, [check_lines])."""
    layout = layout or ac2data.detect_layout(dest) or "ac2"
    game_key = {"acb_sp": "ACB", "acr_sp": "ACR"}.get(layout, "AC2")
    log(f"{layout} verify: reading back {os.path.basename(dest)}...")
    md = ac2data.load(dest, use_cache=False, log=lambda *_a: None, layout=layout)
    by_name = {e.name: e for e in md.entities}
    by_uid = {struct.unpack("<I", e.uid)[0]: e for e in md.entities}

    missing, bad_pos, no_mesh, still_present = [], [], [], []
    for p in (placed or ()):
        e = by_name.get(p["name"])
        if e is None:
            missing.append(p["name"])
            continue
        if e.mesh is None:
            no_mesh.append(p["name"])
        if max(abs(e.matrix[12 + k] - p["matrix"][12 + k]) for k in range(3)) > 0.05:
            bad_pos.append(p["name"])

    for cp in (copies or ()):
        e = by_uid.get(cp["uid"])
        if e is None:
            missing.append(cp["name"])
            continue
        if max(abs(e.matrix[12 + k] - cp["matrix"][12 + k]) for k in range(3)) > 0.05:
            bad_pos.append(cp["name"])

    for mv in (moves or ()):
        e = by_uid.get(mv["uid"])
        if e is None:
            missing.append(f"0x{mv['uid']:08X}")
            continue
        if max(abs(e.matrix[12 + k] - mv["matrix"][12 + k]) for k in range(3)) > 0.05:
            bad_pos.append(e.name)

    for rm in (removes or ()):
        if not rm.get("inline") and rm["uid"] in by_uid:
            still_present.append(f"0x{rm['uid']:08X}")

    # Binary invariant checks on all touched cells
    wanted_entities = {}
    for p in (placed or ()):
        wanted_entities[p["uid"]] = p["solid"]
    for cp in (copies or ()):
        wanted_entities[cp["uid"]] = None  # check IsMerged=0 if InertComponent present
    for mv in (moves or ()):
        if not mv.get("inline"):
            wanted_entities[mv["uid"]] = None
    for cr in (carriers or ()):
        wanted_entities[cr["uid"]] = True

    touched_cells = set()
    for seq in (placed, copies, moves, removes, carriers):
        for item in (seq or ()):
            touched_cells.add(f"Cell{item['cell']:05d}_DataBlock")

    bad_fake = 0
    bad_merged = 0
    dangling_refs = []
    checked_bin = 0
    img = forge_write.ArchiveImage.read(dest)
    key2rec = {templates.record_key(sf): i for i, sf in enumerate(img.files)}
    for sf in img.files:
        rn = templates.record_name(sf)
        if rn not in touched_cells:
            continue
        c_links, pay, _t = templates.split_links(bytes(sf.payload))
        if pay is None:
            continue
        nl = struct.unpack_from("<I", c_links, 0)[0]
        lset = {struct.unpack_from("<I", c_links, 4 + 8 * j)[0] for j in range(nl)}
        d = datafile.decompress(pay)
        f0 = datafile.first_chunk_raw_size(pay)
        c_objs = list(templates.raw_objects(d, f0))
        by_id = {o[0]: o for o in c_objs}
        for oid, nm, kind, at, sz, _body in c_objs:
            blob = d[at:at + sz]
            b0 = _fields_at(blob)
            if kind == ac2data.T_ENTITY and oid in wanted_entities:
                bv = blob.find(ac2data.B_BOUNDING_VOL, b0)
                if bv >= b0 + 10 and abs(struct.unpack_from("<f", blob, bv - 8)[0] - 1.0) < 1e-3:
                    if struct.unpack_from("<H", blob, bv - 10)[0] != 0xFFFF:
                        bad_fake += 1
                want_solid = wanted_entities[oid]
                if not _is_merged_flag_ok(blob, b0, layout=layout, want_solid=want_solid):
                    bad_merged += 1
                checked_bin += 1
            elif kind == ac2data.T_MATERIAL and (new_mats is not None and oid in new_mats):
                ts_b = ac2data._parse_material(blob[b0 - 10:])
                ts_id = struct.unpack("<I", ts_b)[0] if ts_b else 0
                if not ts_id or ts_id not in by_id:
                    dangling_refs.append(f"{rn}/{nm}: missing TextureSet 0x{ts_id:08X}")
                else:
                    tso = by_id[ts_id]
                    ts_slots = ac2data._parse_texture_set(d[tso[3] + (tso[5] - tso[3]) - 10:tso[3] + tso[4]])
                    for s in ts_slots:
                        sid = struct.unpack("<I", s)[0]
                        if sid not in key2rec or sid not in lset:
                            dangling_refs.append(f"{rn}/{nm}: unlinked TextureMap 0x{sid:08X}")
            elif kind == ac2data.T_MESH_SHAPE and (new_shapes is not None and oid in new_shapes):
                sr = ac2data._parse_shape(blob[b0 - 10:], want_materials=True)
                if sr:
                    for cm in sr[4]:
                        if cm:
                            cid = struct.unpack("<I", cm)[0]
                            if cid not in by_id:
                                dangling_refs.append(f"{rn}/{nm}: missing CollisionMaterial 0x{cid:08X}")
                cfi = blob.find(ac2data.B_CFI, b0)
                if cfi < b0 + 4 or blob[cfi - 4:cfi] != b"\x00\x00\x00\x00":
                    dangling_refs.append(f"{rn}/{nm}: missing 4-byte prefix before CollisionFilterInfo")

    ok = (not missing and not no_mesh and not bad_pos and not still_present
          and bad_fake == 0 and bad_merged == 0 and not dangling_refs
          and checked_bin == len(wanted_entities))
    lines = [
        f"read-back: {len(placed or ()) - len([x for x in missing if x in {p['name'] for p in (placed or ())}])}/{len(placed or ())} placed, "
        f"{len(moves or ())} moved, {len(copies or ())} copied, {len(removes or ())} removed"
        + (f", {len(carriers)} merged physics carrier(s)" if carriers else ""),
        f"{game_key} invariants: {checked_bin}/{len(wanted_entities)} checked (FakeCellIndex=0xFFFF: "
        f"{'OK' if bad_fake == 0 else f'{bad_fake} BAD'}, IsMerged=0: {'OK' if bad_merged == 0 else f'{bad_merged} BAD'}, "
        f"refs: {'OK' if not dangling_refs else f'{len(dangling_refs)} DANGLING'})",
    ]
    if missing:
        lines.append(f"MISSING entities: {missing[:5]}")
    if no_mesh:
        lines.append(f"NO MESH entities: {no_mesh[:5]}")
    if bad_pos:
        lines.append(f"POSITION MISMATCH: {bad_pos[:5]}")
    if still_present:
        lines.append(f"STILL PRESENT after remove: {still_present[:5]}")
    if dangling_refs:
        lines.append(f"DANGLING REFS: {dangling_refs[:5]}")
    return ok, lines
