"""Revelations SP builds (user-owned archives: ACR_TEST_WORLDS, names separated by ';', in the configured install)."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT/'forgelib', ROOT/'forgelib'/'maps', ROOT/'studio'/'engine'):
    sys.path.insert(0, str(p))
WORLDS = [w for w in os.environ.get('ACR_TEST_WORLDS', '').split(';') if w]


@unittest.skipUnless(WORLDS, 'ACR_TEST_WORLDS required')
class BuildTests(unittest.TestCase):
    def each(self, make):
        import acr_build
        import acr_sp_edit as E
        from ac2editor import ac2data, acr
        for name in WORLDS:
            with self.subTest(name), tempfile.TemporaryDirectory() as td, patch.object(acr_build, 'WORK', td):
                src = str(E.original_path(name)); before = E.digest(src)
                allowed = acr.eligible(src)
                md = ac2data.load(src, layout=acr.LAYOUT, log=lambda *a: None)
                solid = [e for e in md.entities if e.uid in allowed and allowed[e.uid][2] and e.mesh and e.shapes]
                req, check = make(src, solid)
                res = acr_build.build_request(dict(req, archive=src), log=lambda *a: None)
                self.assertTrue(res['verified'], res['checks'])
                out = {e.uid: e for e in ac2data.load(res['dest'], layout=acr.LAYOUT, use_cache=False, log=lambda *a: None).entities}
                check(src, res, out)
                self.assertEqual(E.digest(src), before)

    @staticmethod
    def at(e, d, turned=False):
        m = np.array(e.matrix, float).reshape(4, 4); m[3, :3] += d
        if turned:
            m[:3, :3] = m[:3, :3] @ np.array([[0, 1, 0], [-1, 0, 0], [0, 0, 1.]])
        return m

    def test_copy_move_remove(self):
        def make(src, solid):
            c, m, r = solid[len(solid)//3], solid[len(solid)//2], solid[1]
            cm, mm = self.at(c, (40, 0, 1), True), self.at(m, (2, 0, 0))

            def check(src, res, out):
                np.testing.assert_allclose(out[bytes.fromhex(res['created'][0])].matrix, cm.ravel(), atol=1e-3)
                np.testing.assert_allclose(out[m.uid].matrix, mm.ravel(), atol=1e-3)
                self.assertNotIn(r.uid, out)
            return dict(copies=[dict(uid=c.uid.hex(), matrix=cm.ravel().tolist())],
                        moves=[dict(uid=m.uid.hex(), matrix=mm.ravel().tolist())], removes=[r.uid.hex()]), check
        self.each(make)

    def test_load_filters_stay(self):
        """An object of some missions only stays one (its cell rewritten around it)."""
        import struct
        from ac2editor import ac2data, templates
        from forge import Forge

        def filters(path):
            out = {}
            with Forge(path) as f:
                for rec in f.records:
                    if not templates._CELL_RE.match(rec.name):
                        continue
                    d, _ = ac2data.decompress_record(f.read(rec))
                    for k in range(struct.unpack_from('<H', d)[0]):
                        oid, _s, ff = struct.unpack_from('<IIH', d, 2+10*k)
                        out[rec.name, oid] = ff
            return out

        def make(src, solid):
            old = filters(src)
            cells = {n for (n, _), v in old.items() if v != 0xFFFF}
            e = next((x for x in solid if x.record in cells), solid[0])

            def check(src, res, out):
                new = filters(res['dest'])
                self.assertEqual({k: new.get(k) for k in old}, old)
            return dict(copies=[dict(uid=e.uid.hex(), matrix=self.at(e, (.5, 0, 0)).ravel().tolist())]), check
        self.each(make)

    def test_own_and_other_models(self):
        def make(src, solid):
            e = solid[20]
            m = self.at(e, (3, 0, 0))
            place = dict(key=src+'|'+e.mesh.hex(), matrix=m.ravel().tolist(), name='t', solid=True)

            def check(src, res, out):
                self.assertEqual((len(res['placed']), len(res['added'])), (1, 2))   # one copied, one built
            return dict(places=[dict(place, climb='native'), dict(place, climb='generated')]), check
        self.each(make)


if __name__ == '__main__':
    unittest.main()
