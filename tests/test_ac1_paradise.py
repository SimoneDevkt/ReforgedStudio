"""Viewer regression tests using the user's own optional Paradise fixture."""
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
for p in (ROOT,ROOT/'forgelib',ROOT/'forgelib'/'maps',ROOT/'studio'/'engine'):
    sys.path.insert(0,str(p))
import ac1_native as N

class ParadiseTests(unittest.TestCase):
    def test_texture_spec(self):
        b=bytearray(167);uid=b'abcd'
        for p in (95,123,151,163):b[p:p+4]=uid
        self.assertEqual(N.texture_spec_target(b),uid)
        b[123]=0
        self.assertIsNone(N.texture_spec_target(b))
        self.assertIsNone(N.texture_spec_target(b[:-1]))

    def test_group_world_matrix(self):
        parent=np.eye(4,dtype='<f4');parent[3,0]=100
        child=np.eye(4,dtype='<f4');child[3,:3]=[101,2,3]
        b=b'\0abcd'+N.U32.pack(N.H('EntityGroup'))+parent.tobytes()
        b+=b'\1wxyz'+N.U32.pack(N.H('Entity'))+child.tobytes()+N.U32.pack(N.H('EntityDescriptor'))+child.T.copy().tobytes()
        r=N.Row(1,N.H('EntityGroup'),'Test',b,b'')
        members=list(N.group_members(r))
        self.assertEqual(len(members),1)
        self.assertEqual(members[0].uid,b'wxyz')
        np.testing.assert_array_equal(N.matrix(members[0].body),child)
        self.assertEqual(list(N.group_members(N.Row(1,r.kind,r.name,b[:-64],b''))),[])

    @unittest.skipUnless(os.environ.get('AC1_PARADISE_ARCHIVE'),'Set AC1_PARADISE_ARCHIVE to original Flashback_Paradise')
    def test_original(self):
        archive=Path(os.environ['AC1_PARADISE_ARCHIVE'])
        rr=[(rec.name,r) for rec,rows in N.read_records(archive) for r in rows]
        self.assertEqual(len(rr),16905)
        groups=[r for _,r in rr if r.kind==N.H('EntityGroup')]
        self.assertEqual(len(groups),85)
        self.assertEqual(sum(len(list(N.group_members(r))) for r in groups),562)
        with tempfile.TemporaryDirectory() as td:
            md=N.load(archive,td)
            self.assertEqual((len(md.entities),len(md.meshes)),(1180,251))
            self.assertEqual(sum(e.mesh is not None for e in md.entities),814)
            self.assertEqual(sum(bool(p) for _,p in md.materials.values()),268)
            slots=[u for v in md.mesh_extra.values() for u in v[2]]
            self.assertEqual(len(slots),990)
            self.assertEqual(sum(bool(md.materials.get(u,('',None))[1]) for u in slots),935)
            self.assertEqual(len({e.uid for e in md.entities}),len(md.entities))
            for e in md.entities:
                self.assertTrue(np.isfinite(e.matrix).all())
            for _,p in md.materials.values():
                if p:self.assertEqual(Path(p).read_bytes()[:4],b'DDS ')

if __name__=='__main__':unittest.main()
