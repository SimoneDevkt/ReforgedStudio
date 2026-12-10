"""AC1 EntityGroups: the objects inside one, moved, copied and removed on their own.

Body: the group's own Entity fields (UID, class, world matrix, components, BoundingVolume, EntityDescriptor, saved
state, the matrix transposed, a byte per component), u32 member count, then the members one after the other: each a
whole Entity (without the status byte a top-level row starts with) or a group like this one, with its own WORLD matrix.
A plain Entity ends with its matrix transposed and a byte per component.
"""
from dataclasses import dataclass
import struct
import numpy as np
import ac1_native as N

ENTITY, GROUP = (N.U32.pack(N.H(k)) for k in ('Entity', 'EntityGroup'))


@dataclass(frozen=True)
class Member(N.Row):
    """One object of a group, as if it were a row of its own."""
    group: bytes = b''


@dataclass(frozen=True)
class Node:
    """A group (kids: its members) or an object (kids: None) at body[start:end]; count: where a group's count is."""
    start: int
    end: int
    count: int = 0
    kids: tuple | None = None


def _transposed(b, start):
    """Offsets of the transposed copies of the matrix of the Entity whose UID is at `start`, after it."""
    pat = N.matrix(b[start-1:start+72]).T.copy().tobytes()
    out, p = [], b.find(pat, start+72)
    while p >= 0:
        out.append(p); p = b.find(pat, p+1)
    return out


def _next(b, at):
    """Where the next Entity or group starts, else the end."""
    while True:
        p = min((q for q in (b.find(ENTITY, at), b.find(GROUP, at)) if q >= 0), default=-1)
        if p < 0:
            return len(b)
        try:
            N.matrix(b[p-5:p+68])
            return p-4
        except (ValueError, struct.error):
            at = p+4


def _node(b, start, depth=0):
    N.need(start+80 <= len(b) and depth < 8, 'Unknown group layout')
    if b[start+4:start+8] == ENTITY:
        return Node(start, _next(b, start+76))
    N.need(b[start+4:start+8] == GROUP, 'Unknown group member')
    for p in _transposed(b, start):             # (sounds repeat the matrix before the one that ends the group's fields)
        q = p+64+N.u32(b, start+73)
        if N.u32(b, start+73) < 64 and q+12 <= len(b) and b[q+8:q+12] in (ENTITY, GROUP) and 0 < N.u32(b, q) < 1000:
            break
    else:
        raise ValueError('Unknown group layout')
    kids, at = [], q+4
    for _ in range(N.u32(b, q)):
        kids.append(_node(b, at, depth+1)); at = kids[-1].end
    return Node(start, at, q, tuple(kids))


def parse(body):
    root = _node(body, 1)
    N.need(root.kids is not None and root.end == len(body), 'Unknown group layout')
    return root


def leaves(node):
    if node.kids is None:
        return [node]
    return [x for k in node.kids for x in leaves(k)]


def uids(body):
    """The UIDs of every object of a group."""
    return {body[x.start:x.start+4] for x in leaves(parse(body))}


def bounds_at(head):
    """Offset of a group's own box in its fields (around its position, along its own axes: 1,125 of 1,125 in Damascus)."""
    d = head.rfind(N.U32.pack(N.H('EntityDescriptor')))
    N.need(d >= 109 and N.u32(head, d-36) == N.H('BoundingVolume'), 'Unknown group bounds')
    return d-32


def members(row):
    """The objects of a group row that end as a plain Entity does; [] for a group this module doesn't know."""
    if row.kind != N.H('EntityGroup'):
        return []
    b = row.body; out = []
    try:
        root = parse(b)
        bounds_at(b[:root.count])
        extra = N.u32(row.raw, 4)-len(b)
        for i, x in enumerate(leaves(root)):
            s, e = x.start, x.end
            at = [p for p in _transposed(b, s) if p < e]
            if not at or e-(at[-1]+64) != N.u32(b, s+73):
                continue
            body = b'\0'+b[s:e]
            raw = struct.pack('<III', N.H('Entity'), extra+len(body), 0)+body
            out.append(Member(N.u32(b, s), N.H('Entity'), f'{row.name}/{i+1}', body, raw, group=row.uid))
    except (ValueError, struct.error):
        return []
    return out


def expand(rows):
    """The rows of a record and the objects inside its groups."""
    for r in rows:
        yield r
        yield from members(r)


def without(row, gone):
    """The group's raw bytes without the members `gone`: what else it says."""
    out, at = row.raw[:len(row.raw)-len(row.body)], 0
    for x in leaves(parse(row.body)):
        if row.body[x.start:x.start+4] in gone:
            out += row.body[at:x.start]; at = x.end
    return out+row.body[at:]


def rebuild(body, changed, removed):
    """The group with members replaced ({uid: body as a row's}) and removed; None when none are left."""
    from ac1_build import bounding

    def emit(x):
        """-> (bytes or None, world corners of what was replaced inside)"""
        uid = body[x.start:x.start+4]
        if x.kids is None:
            if uid in removed:
                return None, []
            new = changed.get(uid)
            if new is None:
                return body[x.start:x.end], []
            box = np.frombuffer(new, '<f4', 6, bounding(new)).astype('f8').reshape(2, 3)+N.matrix(new)[3, :3]
            return new[1:], [[box[i >> k & 1, k] for k in range(3)] for i in range(8)]
        parts, points = [], []
        for k in x.kids:
            raw, p = emit(k)
            if raw is not None:
                parts.append(raw); points += p
        if not parts:
            return None, []
        head = bytearray(body[x.start:x.count])
        if points:
            M = N.matrix(body[x.start-1:x.start+72]).astype('f8')
            rel = np.array(points)-M[3, :3]
            rel = np.vstack([rel, rel@np.linalg.inv(M[:3, :3])])        # (large enough either way round)
            p = bounds_at(bytes(head)); own = struct.unpack_from('<6f', head, p)
            struct.pack_into('<6f', head, p, *np.minimum(own[:3], rel.min(0)), *np.maximum(own[3:], rel.max(0)))
        return bytes(head)+N.U32.pack(len(parts))+b''.join(parts), points

    out, _ = emit(parse(body))
    return None if out is None else body[:1]+out
