"""Objects inside AC1 groups (AC1_MASYAF_ARCHIVE, AC1_TEST_EXE): moved, copied, removed."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT/'forgelib', ROOT/'forgelib'/'maps', ROOT/'studio'/'engine', ROOT/'tests'):
    sys.path.insert(0, str(p))
import ac1_native as N


@unittest.skipUnless(os.environ.get('AC1_MASYAF_ARCHIVE') and os.environ.get('AC1_TEST_EXE'), 'AC1 Masyaf required')
class GroupTests(unittest.TestCase):
    def setUp(self):
        import ac1_build as B
        import ac1_groups as G
        from ac1_reflection import scan
        self.src, self.exe = Path(os.environ['AC1_MASYAF_ARCHIVE']), Path(os.environ['AC1_TEST_EXE'])
        known = {h: t['name'] for h, t in scan(self.exe)['types'].items()}
        self.allowed = B.eligible(self.src, member_types=known)
        self.groups = {}
        for rec, rr in N.read_records(self.src):
            for r in rr:
                mm = [m for m in G.members(r) if m.uid in self.allowed]
                if mm:
                    self.groups[r.uid] = (rec.name, r, mm, len(G.uids(r.body)))

    def build(self, **req):
        import ac1_build as B
        with tempfile.TemporaryDirectory() as td:
            res = B.build(dict(req, archive=str(self.src)), td, exe=self.exe)
            rows = {}
            import ac1_groups as G
            import ac1_cells as C
            for rec, rr in N.read_records(res['dest']):
                changed = False
                for r in G.expand(rr):
                    rows.setdefault(r.uid, (rec.name, r))
                    changed |= r.uid in self.groups and r.body != self.groups[r.uid][1].body
                if changed:
                    self.assertEqual({x.serial for x in C.load_order(rr)}, {x.serial for x in rr})
        return res, rows

    def test_edit(self):
        import ac1_groups as G
        several = [g for g in self.groups.values() if g[3] >= 3 and len(g[2]) >= 3]
        self.assertTrue(several)
        cell, grp, (a, b, c, *_), n = several[0]
        m = N.matrix(a.body).astype(float); m[3, :3] += (1.5, -2, .5)
        t = .7; m[:3, :3] = m[:3, :3]@np.array([[np.cos(t), np.sin(t), 0], [-np.sin(t), np.cos(t), 0], [0, 0, 1]])
        k = N.matrix(c.body).astype(float); k[3, 0] += 1
        res, rows = self.build(moves=[dict(uid=a.uid.hex(), matrix=m.ravel().tolist())], removes=[b.uid.hex()],
                               copies=[dict(uid=c.uid.hex(), matrix=k.ravel().tolist())])
        where, new = rows[grp.uid]
        self.assertEqual(where, cell)
        self.assertEqual(len(G.uids(new.body)), n-1)
        np.testing.assert_allclose(N.matrix(rows[a.uid][1].body), m, atol=1e-4)
        self.assertNotIn(b.uid, rows)
        self.assertEqual(rows[c.uid][1].body, c.body)
        copy = rows[bytes.fromhex(res['created'][0])][1]
        self.assertNotIsInstance(copy, G.Member)
        np.testing.assert_allclose(N.matrix(copy.body), k, atol=1e-4)
        self.assertEqual(res['warnings'], [w for w in res['warnings'] if 'no collision' in w or 'navigation' in w])

    def test_emptied(self):
        """A group goes with its last object."""
        whole = [g for g in self.groups.values() if g[3] == len(g[2])][:8]
        res, rows = self.build(removes=[m.uid.hex() for g in whole for m in g[2]])
        left = {g[1].uid for g in whole if g[1].uid in rows}
        refused = [w for w in res['warnings'] if 'not removed' in w]
        self.assertLessEqual(len(left), len(refused))
        self.assertLess(len(left), len(whole))


if __name__ == '__main__':
    unittest.main()
