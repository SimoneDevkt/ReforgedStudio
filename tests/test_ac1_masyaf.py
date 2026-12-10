"""Masyaf (user-owned archive): SubMeshAOData templates are copyable and build correctly."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT/'forgelib', ROOT/'forgelib'/'maps', ROOT/'studio'/'engine'):
    sys.path.insert(0, str(p))
import ac1_native as N
import ac1_topology as T


class AOTests(unittest.TestCase):
    def test_hash_inside_ao_bytes_is_not_an_object(self):
        n = 12
        b = bytes(20)+bytes([0])+b'\x01\x02\x03\x04'+bytes(4)+N.U32.pack(n)+bytes(n)+bytes(5)+bytes(4)+bytes(20)
        ao = 25
        found = [(8, 'SubMeshInstanceData'), (ao, 'SubMeshAOData'), (ao+10, 'World'), (ao+8+n+5, 'CompiledMeshInstance')]
        self.assertEqual([k for _, k in T.drop_ao_payload(b, found)],
                         ['SubMeshInstanceData', 'SubMeshAOData', 'CompiledMeshInstance'])
        with self.assertRaises(ValueError):
            T.drop_ao_payload(b, found[:-1]+[(ao+8+n+6, 'CompiledMeshInstance')])
        with self.assertRaises(ValueError):
            T.drop_ao_payload(b, found[1:])

    @unittest.skipUnless(os.environ.get('AC1_MASYAF_ARCHIVE') and os.environ.get('AC1_TEST_EXE'), 'AC1 Masyaf required')
    def test_drawn_part_brings_its_collision(self):
        import ac1_build as B
        src = Path(os.environ['AC1_MASYAF_ARCHIVE'])
        row = next(r for _, rr in N.read_records(src) for r in rr if r.uid == bytes.fromhex('0f3f85bd'))
        m = N.matrix(row.body); m[3, 1] -= 34
        with tempfile.TemporaryDirectory() as td:
            res = B.build(dict(archive=str(src), copies=[dict(uid=row.uid.hex(), matrix=m.ravel().tolist())]), td,
                          exe=Path(os.environ['AC1_TEST_EXE']))
            new = {bytes.fromhex(u) for u in res['created']}; got = {}
            fake = {}
            for rec, rr in N.read_records(res['dest']):
                for r in rr:
                    if r.uid in new:
                        got[r.name.split('_RS_')[0]] = r
                        fake[rec.name] = int.from_bytes(r.body[B.bounding(r.body)-14:][:2], 'little')
            self.assertEqual(set(got), {'guardrailwood', 'guardrailwood_Light1'})
            for r in got.values():
                np.testing.assert_allclose(N.matrix(r.body), m, atol=1e-4)
            import ac1_cells as C
            cat = C.Catalog(src)
            self.assertEqual(fake, {c: cat.fake_cell(c) for c in fake})
        self.assertEqual(res['warnings'], [])

    @unittest.skipUnless(os.environ.get('AC1_MASYAF_ARCHIVE') and os.environ.get('AC1_TEST_EXE'), 'AC1 Masyaf required')
    def test_climbable_solid_turned(self):
        """guardrailwood: climbing edges + collision. Its copy renews every identity and its bounds turn with it."""
        import ac1_build as B
        from ac1_reflection import scan
        src = Path(os.environ['AC1_MASYAF_ARCHIVE'])
        known = {h: t['name'] for h, t in scan(Path(os.environ['AC1_TEST_EXE']))['types'].items()}
        rec, rr, row = next((rec, rr, r) for rec, rr in N.read_records(src) for r in rr if r.uid == bytes.fromhex('811f2156'))
        slots = T.identity_slots(row, known)
        m = N.matrix(row.body); m[:3, :3] = m[:3, :3] @ np.array([[0, 1, 0], [-1, 0, 0], [0, 0, 1]], 'f4')
        body = B.transform(rec, rr, row, m.ravel())
        a = np.frombuffer(row.body, '<f4', 6, B.bounding(row.body)); b = np.frombuffer(body, '<f4', 6, B.bounding(body))
        np.testing.assert_allclose(b, [-a[4], a[0], a[2], -a[1], a[3], a[5]], atol=1e-4)
        uid, copy = T.copy_body(row, body, slots, iter(N.U32.pack(0x60000001+i) for i in range(len(slots))))
        self.assertFalse(any(x in copy for x in slots))
        fresh = T.identity_slots(N.Row(N.u32(uid, 0), row.kind, 'x', copy, copy), known)
        self.assertEqual(len(fresh), len(slots))
        again = B.transform(rec, rr, row, N.matrix(row.body).ravel())
        self.assertEqual(again, row.body)

    @unittest.skipUnless(os.environ.get('AC1_MASYAF_ARCHIVE') and os.environ.get('AC1_TEST_EXE'), 'AC1 Masyaf required')
    def test_masyaf_copy(self):
        import ac1_build as B
        from ac1_reflection import scan
        src = Path(os.environ['AC1_MASYAF_ARCHIVE']); exe = Path(os.environ['AC1_TEST_EXE']); before = B.digest(src)
        known = {h: t['name'] for h, t in scan(exe)['types'].items()}
        hit = None
        for rec, rr in N.read_records(src):
            for r in rr:
                if hit or r.kind != N.H('Entity') or N.find_hash(r.body, 'SubMeshAOData') < 0 or N.find_hash(r.body, 'RigidBody') < 0:
                    continue
                try:
                    B.editable(rec, rr, r); slots = T.identity_slots(r, known)
                except ValueError:
                    continue
                hit = (rec.name, r, slots)
        self.assertIsNotNone(hit)
        cell, row, slots = hit
        m = N.matrix(row.body); m[3, 2] += 2
        with tempfile.TemporaryDirectory() as td:
            t = time.time()
            res = B.build(dict(archive=str(src), copies=[dict(uid=row.uid.hex(), matrix=m.ravel().tolist())]), td, exe=exe)
            print(f'Masyaf build {time.time()-t:.0f} s: {row.name} in {cell}')
            self.assertEqual((res['verified'], res['changed_records'], len(res['created'])), (True, 1, 1))
            new = bytes.fromhex(res['created'][0])
            got = [(rec.name, r) for rec, rr in N.read_records(res['dest']) for r in rr if r.uid == new]
            self.assertEqual([x[0] for x in got], [cell])
            copy = got[0][1]
            np.testing.assert_array_equal(N.matrix(copy.body), m)
            fresh = T.identity_slots(copy, known)
            self.assertFalse(set(fresh) & set(slots))
            self.assertEqual([k for _, k in T.typed_headers(copy.body, known)], [k for _, k in T.typed_headers(row.body, known)])
        self.assertEqual(B.digest(src), before)


if __name__ == '__main__':
    unittest.main()
