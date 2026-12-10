"""AC1's height-map terrain (Kingdom, Arsuf), read for the viewport; nothing of it can be edited.

A Terrain holds its height range and offset (f32 at 13 and 29), and the 4 grounds it is painted with, each with
a picture. Heights and grounds come in tiles of 256 x 256 u16, several levels of detail; a tile's key (u32
at 9) is level << 24 | (y + 1023) << 12 | (x + 1023), its samples are the last 131,072 bytes, a row per y, half a metre
apart, y downwards. Height = sample / 65536 * range + offset (measured: 12,547 objects standing on Kingdom's, half of
them within 36 cm). A ground sample is a weight of 0-15 for each ground, the first in the lowest 4 bits.
"""
import numpy as np

import ac1_native as N

SIDE, SAMPLE = 256, .5
STEP = 4                        # samples between two points drawn: 2 m
PICTURE = 6.0                   # metres a ground's picture covers


def _tiles(rows, kind):
    """The finest tiles {(x, y): (row, record, samples)} of a kind."""
    out = {}
    for rec, r in rows:
        if r.kind == N.H(kind) and len(r.body) >= 13+2*SIDE*SIDE:
            k = N.u32(r.body, 9)
            at = (k & 0xfff)-0x3ff, (k >> 12 & 0xfff)-0x3ff
            out.setdefault(k >> 24, {})[at] = (r, rec, np.frombuffer(r.body[-2*SIDE*SIDE:], '<u2').reshape(SIDE, SIDE))
    return out[max(out)] if out else {}


def grounds(body, textures):
    """[picture UID] of the grounds of a Terrain, in the order of their weights (the one that puts Kingdom's rocks on its
    cliffs)."""
    heads, p = [], 9
    while (p := N.find_hash(body, 'TerrainHabitat', p)) >= 0:
        heads.append(p); p += 4
    out = []
    for p, end in zip(heads, heads[1:]):
        pics = [body[q:q+4] for q in range(p, end) if body[q:q+4] in textures]
        pic = next((u for u in pics if 'diffuse' in textures[u][0].lower()), None)
        if pic is not None:
            out.append(pic)
    return out


def pieces(rows, textures):
    """[(uid, name, record, vertices, uv, triangles, ground of each triangle)], [picture UID]; nothing for a map without."""
    rows = list(rows)
    terrain = next((r.body for _, r in rows if r.kind == N.H('Terrain')), None)
    high = _tiles(rows, 'TerrainHeightTile')
    if terrain is None or not high:
        return [], []
    span, base = (float(np.frombuffer(terrain, '<f4', 1, p)[0]) for p in (13, 29))
    N.need(0 < span < 10000 and abs(base) < 10000, 'Unknown terrain heights')
    paint = _tiles(rows, 'TerrainHabitatTile')
    pics = grounds(terrain, textures)
    n = SIDE//STEP
    i = np.arange(n)
    a = (i[:, None]*(n+1)+i[None, :]).ravel()
    quads = np.stack([np.stack([a, a+n+1, a+1], 1), np.stack([a+1, a+n+1, a+n+2], 1)], 1).reshape(-1, 3)
    out = []
    for (x, y), (row, rec, s) in sorted(high.items()):
        g = np.empty((n+1, n+1), np.int64)
        g[:n, :n] = s[::STEP, ::STEP]
        right, below, corner = (high.get(k) for k in ((x+1, y), (x, y+1), (x+1, y+1)))
        g[:n, n] = right[2][::STEP, 0] if right else s[::STEP, -1]
        g[n, :n] = below[2][0, ::STEP] if below else s[-1, ::STEP]
        g[n, n] = corner[2][0, 0] if corner else g[n, n-1]
        if not g.any():
            continue
        u, v = np.meshgrid(np.arange(n+1)*STEP+x*SIDE, np.arange(n+1)*STEP+y*SIDE)
        verts = np.stack([u*SAMPLE, -v*SAMPLE, g*span/65536+base], -1).reshape(-1, 3).astype(np.float32)
        tris = quads[(g.ravel()[quads] > 0).any(1)].astype(np.uint32)       # (no ground where the samples are 0)
        # (-y is down the rows: turned the other way round to face up)
        e = verts[tris]
        up = np.cross(e[:, 1]-e[:, 0], e[:, 2]-e[:, 0])[:, 2] < 0
        tris[up] = tris[up][:, ::-1]
        prim = np.zeros(len(tris), np.int32)
        if pics and (x, y) in paint:
            c = verts[tris].mean(1)
            w = paint[x, y][2][np.clip((-c[:, 1]/SAMPLE-y*SIDE).astype(int), 0, SIDE-1), np.clip((c[:, 0]/SAMPLE-x*SIDE).astype(int), 0, SIDE-1)]
            prim = np.argmax(np.stack([w >> 4*k & 15 for k in range(len(pics))], 1), 1).astype(np.int32)
        out.append((row.uid, row.name, rec, verts, verts[:, :2]/PICTURE, tris, prim))
    return out, pics
