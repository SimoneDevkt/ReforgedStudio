"""Skinned map meshes (VertexFormat 0: elevators, haystacks, carts...) put where the game shows them at rest.

A skinned Mesh's vertices are not in its entity's frame: each is bound to up to four of the mesh's Bones (the palette:
per bone its BoneID and PackedInitialMatrixInverse), and the entity's SkeletonComponent names the Skeleton whose bones
(BoneID, GlobalPosition, GlobalRotation) place them. At rest a vertex v is, in the entity's frame,

    sum over its bones i of  w_i * (Q_i (R_i^T v + t_i) + P_i)

R_i, t_i: the bone's inverse bind (two int16 axes J, K / 32767, the third J x K; translation 3 x 21-bit signed / 65536
m - studio/engine/sp_chars.mesh_bones' decoding), P_i, Q_i: the skeleton bone's global position and rotation
(quaternion x y z w). Drawn raw, Fort Mathieu's elevator stood 5.4 m too low and 2.9 m aside, centred on its origin
(2026-12-19); posed this way it matches its collision (z 0 - 10.85 m) to the centimetre.

Vertex layout (stride 32): int16 x y z (x 10 / 32768 m) and w; normals; int16 u v at +20; four bone bytes at +24
(indices into the sub-mesh's HwBoneToMeshBoneTable) and four weight bytes at +28 (summing to 255).
"""
import struct

import numpy as np


def _obj(v):
    return getattr(v, "obj", None) if hasattr(v, "obj") else (v if hasattr(v, "fields") else None)


def _i(v):
    return int.from_bytes(bytes(v), "little", signed=False) if isinstance(v, (bytes, bytearray)) else int(v)


def _s21(x):
    x &= 0x1FFFFF
    return x - 0x200000 if x & 0x100000 else x


def mesh_skin(fields, obj_of):
    """A Mesh's fields -> dict(bones [(bone id, R (3, 3), t (3,))], index (n, 4) palette indices, weight (n, 4)), or
    None when it isn't skinned (no Bones, not format 0). obj_of: the decoder's object accessor (mapdata._obj)."""
    bones = []
    for b in fields.get("Bones") or []:
        b = obj_of(b)
        pm = obj_of(b.fields.get("PackedInitialMatrixInverse")) if b is not None else None
        if pm is None or not isinstance(b.fields.get("BoneID"), (bytes, bytearray)):
            return None
        f = pm.fields
        J = np.array([struct.unpack("<h", f[k])[0] for k in ("J0", "J1", "J2")], float) / 32767
        K = np.array([struct.unpack("<h", f[k])[0] for k in ("K0", "K1", "K2")], float) / 32767
        q = struct.unpack("<I", f["0x61D57592"])[0] | (struct.unpack("<I", f["0xF8DC2428"])[0] << 32)
        t = np.array([_s21(q), _s21(q >> 21), _s21(q >> 42)], float) / 65536
        bones.append((struct.unpack("<I", b.fields["BoneID"])[0], np.array([np.cross(J, K), J, K]), t))
    if not bones:
        return None
    cm = obj_of(fields["CompiledMesh"])
    md = cm.fields["MeshData"].fields if hasattr(cm.fields["MeshData"], "fields") else obj_of(cm.fields["MeshData"]).fields
    if md["VertexFormat"][0] != 0 or md["VertexStride"][0] < 32:
        return None
    stride = md["VertexStride"][0]
    vb = b"".join(md["VertexBufferData"])
    n = len(vb) // stride
    a = np.frombuffer(vb[:n * stride], np.uint8).reshape(n, stride)
    hw = a[:, 24:28].astype(np.int64)
    weight = a[:, 28:32].astype(np.float64) / 255.0
    prims = [obj_of(p).fields for p in md["StandardPrimitives"]]
    table = np.zeros((n, 42), np.int64)
    for ins in (obj_of(x) for x in cm.fields.get("InstancingData") or []):
        if ins is None:
            continue
        k = _i(ins.fields["SubMeshIndex"])
        if k >= len(prims):
            continue
        lo, nv = _i(prims[k]["MinIndex"]), _i(prims[k]["NumVertices"])
        tb = [x[0] if isinstance(x, (bytes, bytearray)) else int(x) for x in ins.fields["HwBoneToMeshBoneTable"]]
        table[lo:lo + nv, :len(tb)] = tb[:42]
    index = np.take_along_axis(table, np.clip(hw, 0, 41), 1)
    return dict(bones=bones, index=index, weight=weight)


def _quat_mat(q):
    x, y, z, w = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def skeleton_pose(fields, obj_of):
    """A Skeleton's fields -> {bone id: (position (3,), rotation (3, 3))} (its bones' global rest pose).

    Computes global poses by forward kinematics from each bone's LocalPosition (0xE5B929A6) / LocalRotation
    (0x8AE955A2) and Parent (0xC46EF58D), because prop skeletons like Hay_Bale_skul and Charette_Skeleton leave
    GlobalPosition/GlobalRotation zeroed (falling back to GlobalPosition/GlobalRotation when local fields are absent).
    """
    bones = [obj_of(b) for b in (fields.get("Bones") or [])]
    bones = [b for b in bones if b is not None and isinstance(b.fields.get("BoneID"), (bytes, bytearray))]
    by_id = {b.id: b for b in bones if getattr(b, "id", None)}
    cache = {}

    def resolve(b, seen=()):
        bid_key = getattr(b, "id", None) or id(b)
        if bid_key in cache:
            return cache[bid_key]
        lp = b.fields.get("0xE5B929A6") or b.fields.get("LocalPosition")
        lr = b.fields.get("0x8AE955A2") or b.fields.get("LocalRotation")
        if isinstance(lp, (bytes, bytearray)) and len(lp) >= 12 and isinstance(lr, (bytes, bytearray)) and len(lr) >= 16:
            p = np.array(struct.unpack("<3f", lp[:12]), float)
            rot = _quat_mat(struct.unpack("<4f", lr[:16]))
            par = b.fields.get("0xC46EF58D") or b.fields.get("Parent")
            par_id = getattr(par, "link", None) or (getattr(obj_of(par), "id", None) if par is not None else None)
            if par_id and par_id in by_id and par_id != bid_key and par_id not in seen:
                pp, pq = resolve(by_id[par_id], seen + (bid_key,))
                p = pq @ p + pp
                rot = pq @ rot
            cache[bid_key] = (p, rot)
            return p, rot
        p = np.array(struct.unpack("<4f", b.fields["GlobalPosition"]), float)[:3]
        rot = _quat_mat(struct.unpack("<4f", b.fields["GlobalRotation"]))
        cache[bid_key] = (p, rot)
        return p, rot

    out = {}
    for b in bones:
        out[struct.unpack("<I", b.fields["BoneID"])[0]] = resolve(b)
    return out


def posed(verts, skin, pose):
    """The mesh's vertices (n, 3) at the skeleton's rest pose, in the entity's frame; None when a bone the vertices
    use isn't in the skeleton (left as they are)."""
    v = np.asarray(verts, np.float64)
    out = np.zeros_like(v)
    total = np.zeros(len(v))
    for k, (bid, R, t) in enumerate(skin["bones"]):
        sel = (skin["index"] == k) & (skin["weight"] > 0)
        rows = np.nonzero(sel.any(1))[0]
        if not len(rows):
            continue
        if bid not in pose:
            return None
        P, Q = pose[bid]
        world = (v[rows] @ R + t) @ Q.T + P
        w = (skin["weight"][rows] * sel[rows]).sum(1)
        out[rows] += world * w[:, None]
        total[rows] += w
    ok = total > 1e-6
    out[ok] /= total[ok][:, None]
    out[~ok] = v[~ok]
    return out.astype(np.float32)
