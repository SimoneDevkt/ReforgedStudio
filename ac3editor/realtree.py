"""Procedural Ubisoft RealTreeMesh (0xCD0D35E6) geometry decoder for AC2, ACB, ACR, and AC3MP.

RealTreeMesh objects store a serialized in-memory C++ tree skeleton + foliage card table inside
CompiledRealTreeMesh.Data (no static vertex/index buffer):
* Trunk & branches: a tree of spline nodes (parent index, V coordinate, 3D position, radius, tangent)
  tessellated into tapered tubes (sub-mesh 0, bark material).
* Foliage: a table of 3D leaf clusters (position + 3 corner offset vectors + UV template index)
  rendered as 3-vertex triangles (ver 0x10f, AC3MP) or 4-vertex folded quads (ver 0x8a, ACB/ACR/AC2)
  on sub-mesh 1 (foliage material).
"""
import math
import struct

import numpy as np

T_REAL_TREE = 0xCD0D35E6
T_SUB_REAL_TREE = 0xFE8CCC18
T_COMPILED_REAL_TREE = 0x5E5E7E30
B_SUB_REAL_TREE = struct.pack("<I", T_SUB_REAL_TREE)
B_COMPILED_REAL_TREE = struct.pack("<I", T_COMPILED_REAL_TREE)


def _ortho_frame(t, ref=None):
    """Return unit (u, w) perpendicular to unit tangent t, aligned to ref when provided."""
    if ref is not None:
        u = ref - float(np.dot(ref, t)) * t
        lu = float(np.linalg.norm(u))
        if lu > 1e-4:
            u = u / lu
            return u, np.cross(t, u)
    up = np.array([1.0, 0.0, 0.0]) if abs(t[2]) > 0.9 else np.array([0.0, 0.0, 1.0])
    u = np.cross(t, up)
    u /= max(float(np.linalg.norm(u)), 1e-8)
    return u, np.cross(t, u)


def _build_branches(pos, rad, tan, par, vcoord):
    """Tessellate trunk and branch spline nodes into tapered tube triangles -> (verts, tris, uv)."""
    n = len(pos)
    if n < 2:
        return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.uint32), np.zeros((0, 2), np.float32)

    vs, ts, uvs = [], [], []
    base = 0
    used_parent = set()
    ring_cache = {}  # node idx -> (u_axis) for smooth parallel transport along a branch

    for k in range(n):
        p = int(par[k])
        if p < 0 or p >= n or p == k:
            continue
        r0 = float(rad[p])
        r1 = float(rad[k])
        if max(r0, r1) <= 1e-4:
            continue
        p0 = pos[p]
        p1 = pos[k]
        dp = p1 - p0
        dist = float(np.linalg.norm(dp))
        if dist < 1e-4:
            continue
        d_dir = dp / dist

        is_fork = (p in used_parent) or (k != p + 1 and r0 > r1 * 1.35 and r1 > 1e-4)
        used_parent.add(p)

        if is_fork:
            r_start = min(r0, max(r1 * 1.15, 0.01))
            t0 = d_dir
        else:
            r_start = r0
            tp = tan[p]
            ltp = float(np.linalg.norm(tp))
            t0 = (tp / ltp) if (ltp > 0.5 and float(np.dot(tp, d_dir)) > 0.2) else d_dir

        tk = tan[k]
        ltk = float(np.linalg.norm(tk))
        t1 = (tk / ltk) if (ltk > 0.5 and float(np.dot(tk, d_dir)) > 0.2) else d_dir

        rmax = max(r_start, r1)
        sides = 8 if rmax >= 0.25 else (6 if rmax >= 0.08 else 4)

        u0, w0 = _ortho_frame(t0, None if is_fork else ring_cache.get(p))
        u1, w1 = _ortho_frame(t1, u0)
        ring_cache[k] = u1

        v1 = float(vcoord[k])
        v0 = float(vcoord[p])
        if is_fork or v1 < v0 or abs(v1 - v0) > dist * 8.0 + 4.0:
            v0 = v1 - dist * 0.5

        angles = np.linspace(0.0, 2.0 * math.pi, sides + 1, dtype=np.float64)
        ca = np.cos(angles)[:, None]
        sa = np.sin(angles)[:, None]
        ring0 = p0[None, :] + r_start * (ca * u0[None, :] + sa * w0[None, :])
        ring1 = p1[None, :] + r1 * (ca * u1[None, :] + sa * w1[None, :])
        u_row = np.linspace(0.0, 1.0, sides + 1, dtype=np.float32)
        uv0 = np.column_stack([u_row, np.full(sides + 1, v0, np.float32)])
        uv1 = np.column_stack([u_row, np.full(sides + 1, v1, np.float32)])

        vs.append(ring0.astype(np.float32))
        vs.append(ring1.astype(np.float32))
        uvs.append(uv0)
        uvs.append(uv1)

        m = sides + 1
        j = np.arange(sides, dtype=np.uint32)
        b0 = base + j
        b1 = base + m + j
        t_a = np.column_stack([b0, b0 + 1, b1 + 1])
        t_b = np.column_stack([b0, b1 + 1, b1])
        ts.append(t_a)
        ts.append(t_b)
        base += 2 * m

    if not vs:
        return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.uint32), np.zeros((0, 2), np.float32)
    return np.concatenate(vs), np.concatenate(ts), np.concatenate(uvs)


def _decode_v10f(data):
    """Decode AC3MP RealTreeMesh CompiledRealTreeMesh.Data (ver 0x10f, 64-bit pointers)."""
    if len(data) < 0x3A0:
        return "RealTreeMesh v10f truncated"
    n_nodes = struct.unpack_from("<I", data, 0x130)[0]
    p_n1 = struct.unpack_from("<Q", data, 0x138)[0]
    n_leaves = struct.unpack_from("<I", data, 0x160)[0]
    p_lv = struct.unpack_from("<Q", data, 0x168)[0]
    p_ph = struct.unpack_from("<Q", data, 0x1A8)[0]
    n_tpl = struct.unpack_from("<I", data, 0x28C)[0]
    p_tpl = struct.unpack_from("<Q", data, 0x290)[0]
    chk_n, chk_l = struct.unpack_from("<2I", data, 0x380)
    if chk_n != n_nodes or chk_l != n_leaves:
        return "RealTreeMesh v10f header mismatch"
    base = p_ph - 0x380
    p_np, p_lp = struct.unpack_from("<2Q", data, 0x390)
    o_n1 = (p_n1 - base) + 0x10
    o_np = p_np - base
    o_lp = p_lp - base
    o_lv = p_lv - base
    o_tpl = p_tpl - base
    if min(o_n1, o_np, o_lp, o_lv, o_tpl) < 0:
        return "RealTreeMesh v10f bad base"

    # Nodes (n_nodes - 1 real nodes; slot 0 in npose is origin sentinel)
    nr = max(0, n_nodes - 1)
    if nr and (o_n1 + nr * 88 > len(data) or o_np + n_nodes * 32 > len(data)):
        return "RealTreeMesh v10f nodes truncated"
    npos = np.empty((nr, 3), np.float64)
    nrad = np.empty(nr, np.float64)
    ntan = np.empty((nr, 3), np.float64)
    npar = np.empty(nr, np.int32)
    nv = np.empty(nr, np.float64)
    for k in range(nr):
        px, py, pz, r, tx, ty, tz, _ = struct.unpack_from("<8f", data, o_np + (k + 1) * 32)
        npos[k] = (px, py, pz)
        nrad[k] = r
        ntan[k] = (tx, ty, tz)
        nv[k] = struct.unpack_from("<f", data, o_n1 + k * 88 + 16)[0]
        p = struct.unpack_from("<H", data, o_n1 + k * 88 + 28)[0]
        npar[k] = -1 if p == 0xFFFF else p

    # Templates (UV triangles)
    tpl_uvs = []
    for t in range(n_tpl):
        to = o_tpl + t * 56
        if to + 28 > len(data):
            break
        p_uv = struct.unpack_from("<Q", data, to + 16)[0]
        o_uv = p_uv - base
        if 0 <= o_uv and o_uv + 24 <= len(data):
            tpl_uvs.append(np.array(struct.unpack_from("<6f", data, o_uv), np.float32).reshape(3, 2))
        else:
            tpl_uvs.append(np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], np.float32))
    if not tpl_uvs:
        tpl_uvs.append(np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], np.float32))

    # Leaf triangles
    if n_leaves and (o_lp + n_leaves * 32 > len(data) or o_lv + n_leaves * 64 > len(data)):
        return "RealTreeMesh v10f leaves truncated"
    lv_verts = np.empty((n_leaves * 3, 3), np.float32)
    lv_uvs = np.empty((n_leaves * 3, 2), np.float32)
    lv_tris = np.empty((n_leaves, 3), np.uint32)
    kept = 0
    for k in range(n_leaves):
        px, py, pz = struct.unpack_from("<3f", data, o_lp + k * 32)
        lo = o_lv + k * 64
        p_ld = struct.unpack_from("<Q", data, lo + 48)[0]
        o_ld = p_ld - base
        if o_ld < 0 or o_ld + 36 > len(data):
            continue
        ti = data[lo + 57]
        uv3 = tpl_uvs[ti] if ti < len(tpl_uvs) else tpl_uvs[0]
        c = struct.unpack_from("<9f", data, o_ld)
        i = kept * 3
        lv_verts[i] = (px + c[0], py + c[1], pz + c[2])
        lv_verts[i + 1] = (px + c[3], py + c[4], pz + c[5])
        lv_verts[i + 2] = (px + c[6], py + c[7], pz + c[8])
        lv_uvs[i:i + 3] = uv3
        lv_tris[kept] = (i, i + 1, i + 2)
        kept += 1

    return (npos, nrad, ntan, npar, nv), (lv_verts[:kept * 3], lv_tris[:kept], lv_uvs[:kept * 3])


def _decode_v8a(data):
    """Decode ACB / ACR / AC2 RealTreeMesh CompiledRealTreeMesh.Data (ver 0x8a, 32-bit pointers)."""
    if len(data) < 0x380:
        return "RealTreeMesh v8a truncated"
    n_nodes, p_n1, _p_n2, _n_br, _p_b1, _p_b2, n_leaves, p_lv = struct.unpack_from("<8I", data, 0x120)
    _p_360, p_340 = struct.unpack_from("<2I", data, 0x168)
    n_tpl, p_tpl = struct.unpack_from("<2I", data, 0x290)
    base = p_340 - 0x340
    _, _, _, _, n2, l2, _, p_np = struct.unpack_from("<8I", data, 0x340)
    if n2 != n_nodes or l2 != n_leaves:
        return "RealTreeMesh v8a header mismatch"
    p_lp = struct.unpack_from("<I", data, 0x360)[0]
    o_n1 = p_n1 - base
    o_np = p_np - base - 16
    o_lp = p_lp - base - 16
    o_lv = p_lv - base - 16
    o_tpl = p_tpl - base - 16
    if min(o_n1, o_np, o_lp, o_lv, o_tpl) < 0:
        return "RealTreeMesh v8a bad base"

    # Nodes (n_nodes - 1 real nodes; slot 0 in npose is origin sentinel)
    nr = max(0, n_nodes - 1)
    if nr and (o_n1 + nr * 76 > len(data) or o_np + n_nodes * 32 > len(data)):
        return "RealTreeMesh v8a nodes truncated"
    npos = np.empty((nr, 3), np.float64)
    nrad = np.empty(nr, np.float64)
    ntan = np.empty((nr, 3), np.float64)
    npar = np.empty(nr, np.int32)
    nv = np.empty(nr, np.float64)
    for k in range(nr):
        px, py, pz, r, tx, ty, tz, _ = struct.unpack_from("<8f", data, o_np + (k + 1) * 32)
        npos[k] = (px, py, pz)
        nrad[k] = r
        ntan[k] = (tx, ty, tz)
        nv[k] = struct.unpack_from("<f", data, o_n1 + k * 76 + 16)[0]
        p = struct.unpack_from("<H", data, o_n1 + k * 76 + 28)[0]
        npar[k] = -1 if p == 0xFFFF else p

    # Templates (4 UV corners per quad)
    tpl_uvs = []
    for t in range(n_tpl):
        to = o_tpl + 4 + t * 52
        if to + 32 <= len(data):
            tpl_uvs.append(np.array(struct.unpack_from("<8f", data, to), np.float32).reshape(4, 2))
    if not tpl_uvs:
        tpl_uvs.append(np.array([[0.0, 0.0], [1.0, 1.0], [1.0, 0.0], [0.0, 1.0]], np.float32))

    # Leaf folded quads: 4 vertices (P, P+v1, P+v0, P+v2) -> 2 triangles (0,1,2) & (0,2,3)
    if n_leaves and (o_lp + n_leaves * 32 > len(data) or o_lv + n_leaves * 92 > len(data)):
        return "RealTreeMesh v8a leaves truncated"
    lv_verts = np.empty((n_leaves * 4, 3), np.float32)
    lv_uvs = np.empty((n_leaves * 4, 2), np.float32)
    lv_tris = np.empty((n_leaves * 2, 3), np.uint32)
    for k in range(n_leaves):
        px, py, pz = struct.unpack_from("<3f", data, o_lp + k * 32)
        lo = o_lv + k * 92
        c = struct.unpack_from("<9f", data, lo + 48)
        ti = data[lo + 84]
        uv4 = tpl_uvs[ti] if ti < len(tpl_uvs) else tpl_uvs[0]
        o0, o1, o2, o3 = data[lo + 87] & 3, data[lo + 88] & 3, data[lo + 89] & 3, data[lo + 90] & 3
        i = k * 4
        lv_verts[i] = (px, py, pz)
        lv_verts[i + 1] = (px + c[3], py + c[4], pz + c[5])
        lv_verts[i + 2] = (px + c[0], py + c[1], pz + c[2])
        lv_verts[i + 3] = (px + c[6], py + c[7], pz + c[8])
        lv_uvs[i] = uv4[o0]
        lv_uvs[i + 1] = uv4[o1]
        lv_uvs[i + 2] = uv4[o2]
        lv_uvs[i + 3] = uv4[o3]
        lv_tris[k * 2] = (i, i + 1, i + 2)
        lv_tris[k * 2 + 1] = (i, i + 2, i + 3)

    return (npos, nrad, ntan, npar, nv), (lv_verts, lv_tris, lv_uvs)


def decode(data, sub_mats):
    """CompiledRealTreeMesh.Data bytes + [(sub_idx, mat_uid_bytes)] ->
    (verts f32 (nv,3), tris u32 (nt,3), uv f32 (nv,2), prim i32 (nt,), mat_uids), or error str."""
    if len(data) < 0x18:
        return "RealTreeMesh too short"
    ver = struct.unpack_from("<I", data, 0)[0]
    if ver == 0x10F:
        parsed = _decode_v10f(data)
    elif ver == 0x8A:
        parsed = _decode_v8a(data)
    else:
        return f"RealTreeMesh unsupported version 0x{ver:x}"
    if isinstance(parsed, str):
        return parsed

    (npos, nrad, ntan, npar, nv), (lv_v, lv_t, lv_uv) = parsed
    br_v, br_t, br_uv = _build_branches(npos, nrad, ntan, npar, nv)

    mat_by_sub = {int(si): m for si, m in sub_mats if m is not None}
    bark_mat = mat_by_sub.get(0) or (sub_mats[0][1] if sub_mats else None)
    leaf_mat = mat_by_sub.get(1) or (sub_mats[1][1] if len(sub_mats) > 1 else bark_mat)

    verts_parts, tris_parts, uv_parts, prim_parts, mats = [], [], [], [], []
    base = 0
    if len(br_t):
        verts_parts.append(br_v)
        tris_parts.append(br_t)
        uv_parts.append(br_uv)
        prim_parts.append(np.full(len(br_t), len(mats), np.int32))
        mats.append(bark_mat)
        base += len(br_v)
    if len(lv_t):
        verts_parts.append(lv_v)
        tris_parts.append(lv_t + base)
        uv_parts.append(lv_uv)
        prim_parts.append(np.full(len(lv_t), len(mats), np.int32))
        mats.append(leaf_mat)
    if not tris_parts:
        return "RealTreeMesh empty"
    return (np.concatenate(verts_parts).astype(np.float32),
            np.concatenate(tris_parts).astype(np.uint32),
            np.concatenate(uv_parts).astype(np.float32),
            np.concatenate(prim_parts).astype(np.int32),
            mats)


def parse_ac2_body(body):
    """Extract (verts, tris, uv, prim, mat_uids) from a raw AC2/ACB/ACR RealTreeMesh object body, or error str."""
    sub_mats = []
    pos = 0
    while (pos := body.find(B_SUB_REAL_TREE, pos)) >= 0:
        if pos + 14 <= len(body) and body[pos + 4] == 1:
            mat_oid = struct.unpack_from("<I", body, pos + 6)[0]
            sub_idx = struct.unpack_from("<I", body, pos + 10)[0]
            if mat_oid:
                sub_mats.append((sub_idx, struct.pack("<I", mat_oid)))
        pos += 4
    p = body.find(B_COMPILED_REAL_TREE)
    if p < 0 or p + 8 > len(body):
        return "RealTreeMesh missing CompiledRealTreeMesh"
    dlen = struct.unpack_from("<I", body, p + 4)[0]
    if p + 8 + dlen > len(body):
        return "RealTreeMesh data truncated"
    return decode(body[p + 8:p + 8 + dlen], sub_mats)
