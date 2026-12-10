"""Library models built into AC1 maps (AC1_ASSET_WORLDS: archives separated by ';'; needs the Library's own prefs)."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT/'forgelib', ROOT/'forgelib'/'maps', ROOT/'studio'/'engine'):
    sys.path.insert(0, str(p))
import ac1_native as N
import ac1_topology as T

WORLDS = [w for w in os.environ.get('AC1_ASSET_WORLDS', '').split(';') if w]
KEY = os.environ.get('AC1_ASSET_KEY')           # a Library key, "archive|mesh"


@unittest.skipUnless(WORLDS and KEY and os.environ.get('AC1_TEST_EXE'), 'AC1_ASSET_WORLDS, AC1_ASSET_KEY required')
class AssetTests(unittest.TestCase):
    def test_outside_model(self):
        import ac1_assets as A
        import ac1_build as B
        import ac1_cells as C
        from ac1_reflection import scan
        exe = Path(os.environ['AC1_TEST_EXE'])
        known = {h: t['name'] for h, t in scan(exe)['types'].items()}
        for world in WORLDS:
            src = Path(world); before = B.digest(src)
            cat = C.Catalog(src)
            x0, y0, x1, y1 = cat.bounds[next(n for n, r in cat.bounds.items() if C.side(r) <= 32)]
            a = .6; m = np.eye(4); m[:3, :3] = np.array([[np.cos(a), np.sin(a), 0], [-np.sin(a), np.cos(a), 0], [0, 0, 1]])
            m[3, :3] = ((x0+x1)/2, (y0+y1)/2, 40)
            big = m.copy(); big[:3, :3] *= 2; big[3, 2] += 10
            places = [dict(key=KEY, name='t', matrix=x.ravel().tolist(), solid=s, climb='generated' if s else 'none')
                      for x, s in ((m, True), (big, True), (m, False))]
            with self.subTest(src.name), tempfile.TemporaryDirectory() as td:
                res = B.build(dict(archive=str(src), places=places), td, exe=exe)
                self.assertTrue(res['verified'])
                new = {bytes.fromhex(u) for u in res['placed']}
                out = C.Catalog(res['dest']); by = {}; rows = {}
                for rec, rr in N.read_records(res['dest']):
                    for r in rr:
                        if r.uid:
                            by.setdefault(r.uid, r)
                        if r.uid in new:
                            rows[r.uid] = (rec, rr, r)
                self.assertEqual(set(rows), new)
                # The game would read every row of the cell, in the order they are in, to the last texture.
                for rec, rr, r in rows.values():
                    place = {N.U32.pack(x.serial): i for i, x in enumerate(rr)}
                    self.assertEqual([x.serial for x in C.load_order(rr, place)], [x.serial for x in rr])
                solid = 0
                for rec, rr, r in rows.values():
                    B.editable(rec, rr, r); T.identity_slots(r, known)      # (one more object that can be copied)
                    d = dict((k, p) for p, k in A.headers(r.body, known))
                    mesh = by[r.body[d['Visual']+5:d['Visual']+9]]
                    v = N.mesh(mesh.body)[0]
                    mat = by[N.mesh(mesh.body)[4][0]]
                    self.assertEqual(mat.body[9:13], A.STANDARD)        # (lit per pixel, with a normal map)
                    self.assertIsNotNone(A.standard_kind(mat.body))
                    normal = by[by[mat.body[13:17]].body[13:17]]
                    self.assertIsNotNone(N.dds(by[normal.body[163:167]].body))
                    spec = by[by[mat.body[13:17]].body[9:13]]
                    self.assertIsNotNone(N.dds(by[spec.body[163:167]].body))
                    self.assertEqual(out.closure(r, rec.name), [])     # everything it names is there
                    w = v@N.matrix(r.body)[:3, :3]
                    box = np.frombuffer(r.body, '<f4', 6, B.bounding(r.body))
                    self.assertTrue((box[:3] <= w.min(0)+.02).all() and (box[3:] >= w.max(0)-.02).all())
                    if 'RigidBody' in d:
                        solid += 1
                        sv, st, _ = N.shape(by[r.body[d['RigidBody']+20:d['RigidBody']+24]].body)
                        self.assertTrue(len(st))
                        from ac1_climb import guidance
                        print(src.name, r.name, len(guidance(r.body)), 'edges', len(st), 'collision triangles')
                self.assertEqual(solid, 2)
            self.assertEqual(B.digest(src), before)


if __name__ == '__main__':
    unittest.main()
