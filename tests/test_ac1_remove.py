"""AC1 removals (AC1_MASYAF_ARCHIVE, AC1_TEST_EXE): what stays in the map still finds every resource it found before."""
import os
from pathlib import Path
import random
import sys
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT/'forgelib', ROOT/'forgelib'/'maps', ROOT/'studio'/'engine'):
    sys.path.insert(0, str(p))
import ac1_native as N
import ac1_topology as T


def lacking(C, cat, uids):
    """{(cell, row): the resources it names that aren't in memory with the cell}"""
    out = {}
    for rec, rr in N.read_records(cat.archive):
        if rec.name not in cat.bounds:
            continue
        near = cat.loaded_with(rec.name)
        listed = set().union(*(cat.deps.get(n, ()) for n in near))
        for r in rr:
            if r.kind != N.H('GridCellDataBlock'):
                out[rec.name, r.uid] = {u for u in C.references(r, uids)
                                        if u not in listed and not near.intersection(cat.where.get(u, ()))}
    return out


class FinderTests(unittest.TestCase):
    def test_any_alignment(self):
        find = T._finder([b'\x11\x22\x33\x44', b'\x55\x66\x77\x88'])
        for k in range(4):
            self.assertEqual(find(bytes(k)+b'\x11\x22\x33\x44'), {b'\x11\x22\x33\x44'})
        self.assertEqual(find(b'\x11\x22\x33'), set())
        self.assertEqual(find(b''), set())


@unittest.skipUnless(os.environ.get('AC1_MASYAF_ARCHIVE') and os.environ.get('AC1_TEST_EXE'), 'AC1 Masyaf required')
class RemoveTests(unittest.TestCase):
    def test_removals(self):
        import ac1_build as B
        import ac1_cells as C
        src = Path(os.environ['AC1_MASYAF_ARCHIVE']); before = B.digest(src)
        pick = random.Random(7).sample(sorted(B.eligible(src)), 400)
        with tempfile.TemporaryDirectory() as td:
            res = B.build(dict(archive=str(src), removes=[u.hex() for u in pick]), td, exe=Path(os.environ['AC1_TEST_EXE']))
            refused = [w for w in res['warnings'] if 'not removed' in w]
            self.assertLess(len(refused), 80)
            left = {r.uid for _, rr in N.read_records(res['dest']) for r in rr}
            self.assertEqual(len(left & set(pick)), len(refused))
            old, new = C.Catalog(src), C.Catalog(res['dest'])
            a, b = lacking(C, old, old.uids), lacking(C, new, old.uids)
            self.assertEqual({k: v-a.get(k, set()) for k, v in b.items() if v-a.get(k, set())}, {})
        self.assertEqual(B.digest(src), before)

    def test_only_refused(self):
        """A removal that can't be made doesn't make an empty build."""
        import ac1_build as B
        with tempfile.TemporaryDirectory() as td, self.assertRaises(ValueError):
            B.build(dict(archive=os.environ['AC1_MASYAF_ARCHIVE'], removes=['01020304']), td, exe=Path(os.environ['AC1_TEST_EXE']))


if __name__ == '__main__':
    unittest.main()
