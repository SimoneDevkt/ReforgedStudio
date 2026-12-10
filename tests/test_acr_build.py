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


OTHER = os.environ.get('ACR_ASSET_KEY')      # (a library model of another map or game)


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

    def test_groups(self):
        """A group's objects: one moved, one copied, one taken out; another group emptied."""
        from ac2editor import acr
        for name in WORLDS:
            with self.subTest(name):
                groups = groups_of(name)
                several = [g for g in groups if len(g[2]) >= 3]
                if not several:
                    continue
                (_gid, _all, (a, b, c, *_)), whole = several[0], next(g for g in groups if g[1] == len(g[2]) and g is not several[0])
                am, cm = matrix(a), matrix(c)
                am[3, :3] += (1, -1, .5); am[:3, :3] = am[:3, :3] @ np.array([[0, 1, 0], [-1, 0, 0], [0, 0, 1.]])
                cm[3, :3] += (2, 0, 0)

                def make(src, solid):
                    def check(src, res, out):
                        refused = ' '.join(w for w in res['warnings'] if 'not removed' in w)
                        np.testing.assert_allclose(out[a[0]].matrix, am.ravel(), atol=1e-3)
                        np.testing.assert_allclose(out[c[0]].matrix, cm.ravel()*0+matrix(c).ravel(), atol=1e-3)
                        np.testing.assert_allclose(out[bytes.fromhex(res['created'][0])].matrix, cm.ravel(), atol=1e-3)
                        if not refused:
                            self.assertNotIn(b[0], out)
                            for m in whole[2]:
                                self.assertNotIn(m[0], out)
                    return dict(moves=[dict(uid=a[0].hex(), matrix=am.ravel().tolist())],
                                copies=[dict(uid=c[0].hex(), matrix=cm.ravel().tolist())],
                                removes=[b[0].hex(), *(m[0].hex() for m in whole[2])]), check
                with patch.object(sys.modules[__name__], 'WORLDS', [name]):
                    self.each(make)

    def test_sizes(self):
        """Objects, copies and models at another size: mesh, collision and edges that size, the matrix not."""
        def make(src, solid):
            from ac2editor import ac2data, acr
            step = max(1, len(solid)//24)
            pick = [e for e in solid[::step] if e.group is None][:20]

            def req(e, s):
                m = self.at(e, (0, 0, .5)); m[:3, :3] *= s
                return dict(uid=e.uid.hex(), matrix=m.ravel().tolist(), name=e.name)
            sizes = {e.uid: (.5, 1.5, 2.5)[i % 3] for i, e in enumerate(pick)}
            half = len(pick)//2
            old = ac2data.load(src, layout=acr.LAYOUT, log=lambda *a: None)

            def check(src, res, out):
                left = [w for w in res['warnings'] if 'left' in w]
                new = ac2data.load(res['dest'], layout=acr.LAYOUT, use_cache=False, log=lambda *a: None)
                done = 0
                for e in pick[:half]:
                    n, s = out[e.uid], sizes[e.uid]
                    if any(e.name in w for w in left):
                        continue
                    done += 1
                    np.testing.assert_allclose(np.reshape(n.matrix, (4, 4))[:3, :3], np.reshape(e.matrix, (4, 4))[:3, :3], atol=1e-3)
                    np.testing.assert_allclose(new.meshes[n.mesh][1], old.meshes[e.mesh][1]*s, atol=.01*s)
                    for x, y in zip(e.shapes, n.shapes):
                        np.testing.assert_allclose(new.shapes[y][1], old.shapes[x][1]*s, rtol=1e-3, atol=2e-3)
                        np.testing.assert_array_equal(new.shapes[y][2], old.shapes[x][2])
                print(os.path.basename(src), done, 'resized,', len(res['created']), 'copies;', left[:4])
                self.assertGreater(done, half*.6)
            return dict(moves=[req(e, sizes[e.uid]) for e in pick[:half]], copies=[req(e, sizes[e.uid]) for e in pick[half:]]), check
        self.each(make)

    def test_sizes_in_groups(self):
        """Objects of groups at twice their size: mesh and collision that size, the matrix not."""
        from ac2editor import acr
        for name in WORLDS:
            members = [m for g in groups_of(name) for m in g[2]]
            pick = members[::max(1, len(members)//12)][:12]
            if not pick:
                continue

            def make(src, solid):
                from ac2editor import ac2data
                old = ac2data.load(src, layout=acr.LAYOUT, log=lambda *a: None)
                was = {e.uid: e for e in old.entities}

                def req(m):
                    x = matrix(m); x[3, :3] += (0, 0, .5); x[:3, :3] *= 2
                    return dict(uid=m[0].hex(), matrix=x.ravel().tolist())

                def check(src, res, out):
                    left = [w for w in res['warnings'] if 'left' in w]
                    new = ac2data.load(res['dest'], layout=acr.LAYOUT, use_cache=False, log=lambda *a: None)
                    done = 0
                    for m in pick:
                        e, n = was[m[0]], out[m[0]]
                        np.testing.assert_allclose(np.reshape(n.matrix, (4, 4))[:3, :3], matrix(m)[:3, :3], atol=1e-3)
                        if n.mesh == e.mesh and n.shapes == e.shapes:
                            continue
                        done += 1
                        if e.mesh is not None:
                            np.testing.assert_allclose(new.meshes[n.mesh][1], old.meshes[e.mesh][1]*2, atol=.02)
                        for x, y in zip(e.shapes, n.shapes):
                            np.testing.assert_allclose(new.shapes[y][1], old.shapes[x][1]*2, rtol=1e-3, atol=2e-3)
                    print(os.path.basename(src), done, 'of', len(pick), 'resized in groups;', res['warnings'][:5])
                    self.assertGreaterEqual(done+len(left), len(pick))
                return dict(moves=[req(m) for m in pick]), check
            with patch.object(sys.modules[__name__], 'WORLDS', [name]):
                self.each(make)

    def test_other_models(self):
        """A model that isn't the map's, built (Final Temple and three more borrow their templates)."""
        if not OTHER:
            self.skipTest('ACR_ASSET_KEY required')

        def make(src, solid):
            m = self.at(solid[0], (2, 0, 1))

            def check(src, res, out):
                self.assertEqual([p['solid'] for p in res['placed']], [True])
            return dict(places=[dict(key=OTHER, matrix=m.ravel().tolist(), name='t', solid=True, climb='generated')]), check
        self.each(make)

    def test_resized_model(self):
        def make(src, solid):
            e = solid[10]
            m = self.at(e, (3, 0, 0)); m[:3, :3] *= 2

            def check(src, res, out):
                o = out[bytes.fromhex(res['created'][-1])]
                r = np.reshape(o.matrix, (4, 4))[:3, :3]
                np.testing.assert_allclose(r @ r.T, np.eye(3), atol=1e-3)
            return dict(places=[dict(key=src+'|'+e.mesh.hex(), matrix=m.ravel().tolist(), name='t', solid=True, climb='generated')]), check
        self.each(make)

    def test_kept_and_left(self):
        """What other objects name isn't removed; what can't be done doesn't stop the rest."""
        import struct
        from ac2editor import acr
        import acr_sp_edit as E

        def make(src, solid):
            named = acr.named_by(src, {struct.unpack('<I', e.uid)[0] for e in solid})
            keep = next(e for e in solid if struct.unpack('<I', e.uid)[0] in named)
            e = next(x for x in solid if x.uid != keep.uid and x.group is None)
            bad = self.at(e, (1, 0, 0)); bad[0, :3] *= -1

            def check(src, res, out):
                self.assertIn(keep.uid, out)
                self.assertEqual(sum('not removed' in w for w in res['warnings']), 1)
                self.assertEqual(sum('left out' in w for w in res['warnings']), 1)
            return dict(removes=[keep.uid.hex()], moves=[dict(uid=e.uid.hex(), matrix=self.at(e, (1, 0, 0)).ravel().tolist())],
                        copies=[dict(uid=e.uid.hex(), matrix=bad.ravel().tolist())]), check
        self.each(make)


def matrix(member):
    return np.array(member[1], float).reshape(4, 4).copy()


def groups_of(name):
    """[(group, how many objects it holds, [(uid, matrix) of the ones that can be edited])]"""
    import struct
    import acr_sp_edit as E
    from ac2editor import ac2data, acr, templates
    from forge import Forge
    src = str(E.original_path(name)); allowed = acr.eligible(src); out = []
    with Forge(src) as f:
        for rec in f.records:
            if not templates._CELL_RE.match(rec.name):
                continue
            d, first = ac2data.decompress_record(f.read(rec))
            if d is None:
                continue
            for oid, _n, kind, body in ac2data.walk_record(d, first):
                if kind != ac2data.T_ENTITY_GROUP:
                    continue
                try:
                    root = acr.decode(body)
                except ValueError:
                    continue
                mm = [(struct.pack('<I', u), np.frombuffer(r.obj.fields['GlobalMatrix'], '<f4')) for u, r in acr.member_objects(root)]
                ok = [m for m in mm if m[0] in allowed]
                if ok:
                    out.append((oid, len(root.obj.fields['Entities']), ok))
    return out


if __name__ == '__main__':
    unittest.main()
