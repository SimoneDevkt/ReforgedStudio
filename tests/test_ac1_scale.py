"""AC1 objects at another size, and builds that leave out what can't be done (AC1_MASYAF_ARCHIVE, AC1_TEST_EXE)."""
import os
from pathlib import Path
import random
import sys
import tempfile
import unittest
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT/'forgelib', ROOT/'forgelib'/'maps', ROOT/'studio'/'engine', ROOT/'tests'):
    sys.path.insert(0, str(p))
import ac1_native as N
import ac1_topology as T


class SplitTests(unittest.TestCase):
    def test_split(self):
        import ac1_scale as S
        a = .4; old = np.eye(4); old[:3, :3] = [[np.cos(a), np.sin(a), 0], [-np.sin(a), np.cos(a), 0], [0, 0, 1]]
        new = old.copy(); new[:3, :3] *= 1.7; new[3, :3] = (1, 2, 3)
        rigid, size = S.split(old, new.ravel())
        self.assertAlmostEqual(size, 1.7)
        np.testing.assert_allclose(rigid[:3, :3], old[:3, :3], atol=1e-9)
        for bad in (np.diag([1, 2, 1, 1.]), np.diag([-1, 1, 1, 1.]), np.diag([0, 1, 1, 1.])):
            with self.assertRaises(ValueError):
                S.split(old, (bad@old).ravel())


@unittest.skipUnless(os.environ.get('AC1_MASYAF_ARCHIVE') and os.environ.get('AC1_TEST_EXE'), 'AC1 Masyaf required')
class ScaleTests(unittest.TestCase):
    def setUp(self):
        self.src, self.exe = Path(os.environ['AC1_MASYAF_ARCHIVE']), Path(os.environ['AC1_TEST_EXE'])
        self.shared = [p for p in (self.exe.parent/n for n in ('DataPC.forge', 'DataPC_Common.forge', 'DataPC_Extra.forge')) if p.is_file()]

    def test_sizes(self):
        import ac1_build as B
        import ac1_cells as C
        import ac1_groups as G
        import ac1_mopp
        import ac1_scale as S
        from ac1_climb import guidance
        from ac1_reflection import scan
        from test_ac1_remove import lacking
        src = self.src
        known = {h: t['name'] for h, t in scan(self.exe)['types'].items()}
        allowed = B.eligible(src, member_types=known)
        rows, by = {}, {}
        for rec, rr in N.read_records(src):
            for r in G.expand(rr):
                if r.uid in allowed and r.kind == N.H('Entity'):
                    rows[r.uid] = r
                elif r.uid:
                    by.setdefault(r.uid, r)
        kinds = {N.H(k) for k in ('Mesh', 'LODSelector', 'MeshShape')}
        for p in self.shared:
            for _, rr in N.read_records(p):
                for r in rr:
                    if r.kind in kinds:
                        by.setdefault(r.uid, r)
        pick = random.Random(3).sample(sorted(rows), 90)

        def size(i):
            return (.5, 1.5, 3)[i % 3]

        def at(u, i):
            m = N.matrix(rows[u].body).astype(float); m[:3, :3] *= size(i); m[3, 2] += 1
            return m.ravel().tolist()
        moves = [dict(uid=u.hex(), matrix=at(u, i)) for i, u in enumerate(pick[:45])]
        copies = [dict(uid=u.hex(), matrix=at(u, i)) for i, u in enumerate(pick[45:])]
        with tempfile.TemporaryDirectory() as td:
            res = B.build(dict(archive=str(src), moves=moves, copies=copies), td, exe=self.exe, shared=self.shared)
            self.assertTrue(res['verified'])
            new, where, seen = {}, {}, {rec.name: [r.raw for r in rr] for rec, rr in N.read_records(src)}
            cat = C.Catalog(res['dest'])
            for rec, rr in N.read_records(res['dest']):
                for r in G.expand(rr):
                    if r.kind == N.H('Entity'):
                        new.setdefault(r.uid, r)
                    elif r.uid:
                        where.setdefault(r.uid, r)
                if rec.name in cat.bounds and seen[rec.name] != [r.raw for r in rr]:
                    self.assertEqual({x.serial for x in C.load_order(rr)}, {x.serial for x in rr})
            old = C.Catalog(src)
            a, b = lacking(C, old, old.uids), lacking(C, cat, np.unique(np.concatenate([old.uids, cat.uids])))
            self.assertEqual({k: v-a.get(k, set()) for k, v in b.items() if v-a.get(k, set())}, {})

        def mesh_of(r, table):
            v = table[r.body[88:92]]
            if v.kind == N.H('LODSelector'):
                v = next(table[v.body[p:p+4]] for p in S.lods(v.body) if v.body[p:p+4] in table)
            return N.mesh(v.body)

        def parts(r):
            return {k: p for p, k in T.drop_ao_payload(r.body, T.typed_headers(r.body, known))}
        left = [w for w in res['warnings'] if 'left as it was' in w]
        done = collisions = 0
        for i, u in enumerate(pick[:45]):
            was, now, s = rows[u], new[u], size(i)
            if was.body == now.body:
                continue
            done += 1
            np.testing.assert_allclose(N.matrix(was.body)[:3, :3], N.matrix(now.body)[:3, :3], atol=1e-4)
            p, q = (np.frombuffer(r.body, '<f4', 6, B.bounding(r.body)) for r in (was, now))
            np.testing.assert_allclose(q, s*p, rtol=1e-4, atol=1e-3)
            x, y = mesh_of(was, by), mesh_of(now, where)
            np.testing.assert_allclose(x[0]*s, y[0], atol=.004*s+.002)
            np.testing.assert_array_equal(x[1], y[1])
            self.assertEqual(x[4], y[4])
            d0, d1 = parts(was), parts(now)
            if 'RigidBody' in d0:
                collisions += 1
                s0 = by[was.body[d0['RigidBody']+20:d0['RigidBody']+24]]
                s1 = where[now.body[d1['RigidBody']+20:d1['RigidBody']+24]]
                np.testing.assert_allclose(N.shape(s0.body)[0]*s, N.shape(s1.body)[0], rtol=1e-4, atol=1e-3)
                n = N.u32(s1.body, 9); code = s1.body[17+16*n:17+16*n+N.u32(s1.body, 13+16*n)]
                self.assertEqual(sorted(ac1_mopp.triangles(code)), list(range(len(N.shape(s1.body)[1]))))
            if 'GuidanceSystem' in d0:
                g0, g1 = guidance(was.body), guidance(now.body)
                self.assertEqual(len(g0), len(g1))
                for e, f in zip(g0, g1):
                    np.testing.assert_allclose(e[1]*s, f[1], atol=.01*s)
        print(done, 'resized in place,', len(res['created']), 'copies,', collisions, 'collisions;', len(left), 'left:', left[:8])
        self.assertGreater(done, 30)
        self.assertGreater(collisions, 5)
        self.assertGreater(len(res['created']), 30)

    def test_rest_is_built(self):
        """An object that can't be edited doesn't stop the others."""
        import ac1_build as B
        u = sorted(B.eligible(self.src))[0]
        row = next(r for _, rr in N.read_records(self.src) for r in rr if r.uid == u)
        m = N.matrix(row.body).astype(float); m[3, 2] += .5
        mirror = m.copy(); mirror[0, :3] *= -1
        bad = dict(uid='01020304', matrix=m.ravel().tolist())
        with tempfile.TemporaryDirectory() as td:
            res = B.build(dict(archive=str(self.src), moves=[dict(uid=u.hex(), matrix=m.ravel().tolist()), bad],
                               copies=[dict(uid=u.hex(), matrix=mirror.ravel().tolist())]), td, exe=self.exe)
            self.assertEqual(sum('left as it was' in w for w in res['warnings']), 2)
        with tempfile.TemporaryDirectory() as td, self.assertRaises(ValueError):
            B.build(dict(archive=str(self.src), moves=[bad]), td, exe=self.exe)


if __name__ == '__main__':
    unittest.main()
