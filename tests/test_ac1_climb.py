"""AC1 native guidance and offline rotation regression tests."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
import struct
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
for p in (ROOT,ROOT/'forgelib',ROOT/'forgelib'/'maps',ROOT/'studio'/'engine'):
    sys.path.insert(0,str(p))
import ac1_native as N
import ac1_climb as C

class ClimbTests(unittest.TestCase):
    def test_guidance(self):
        matrix=np.eye(4,dtype='<f4').tobytes()
        body=b'\0abcd'+N.U32.pack(N.H('Entity'))+matrix
        body+=N.U32.pack(N.H('GuidanceSystem'))+struct.pack('<BI',1,1)
        body+=struct.pack('<IIBIII8f',0,N.H('GuidanceObject'),1,1,0,1,0,0,1,0,1,0,0,0)
        body+=struct.pack('<I6HII',6,32768,32768,32768,32968,32768,32768,0,N.H('EdgeFilter'))
        edges=C.guidance(body)
        self.assertEqual(len(edges),1)
        np.testing.assert_allclose(edges[0][1],[0,0,0],atol=1e-8)
        np.testing.assert_allclose(edges[0][2],[1,0,0],atol=1e-8)
        with self.assertRaises(ValueError):C.guidance(body[:-4])

    @unittest.skipUnless(os.environ.get('AC1_PARADISE_ARCHIVE'),'Set original Paradise archive')
    def test_original_climb(self):
        r=C.climb_data(os.environ['AC1_PARADISE_ARCHIVE'])
        self.assertEqual(r['counts']['systems'],344)
        self.assertEqual(len(r['edges']),11895)
        self.assertEqual(len(r['owners']),len(r['edges']))
        self.assertTrue(np.isfinite(r['edges']).all())

    @unittest.skipUnless(os.environ.get('AC1_TEST_ARCHIVE'),'Set original LoadingRoom2 archive')
    def test_original_rotation(self):
        p=Path(os.environ['AC1_TEST_ARCHIVE'])
        with tempfile.TemporaryDirectory() as td:
            r=N.probe_move(p,Path(td)/p.name,'3d18ed1b',[0,0,0],yaw=10)
            self.assertEqual(r['unchanged_records'],22)
            a=np.array(r['old_matrix']).reshape(4,4);b=np.array(r['new_matrix']).reshape(4,4)
            np.testing.assert_allclose(a[3],b[3],atol=1e-7)
            np.testing.assert_allclose(a[:3,:3]@a[:3,:3].T,b[:3,:3]@b[:3,:3].T,atol=1e-6)
            self.assertFalse(r['runtime_verified'])
            with self.assertRaises(ValueError):N.probe_move(p,Path(td)/'bad.forge','3d18ed1b',[0,0,0],yaw=16)

if __name__=='__main__':unittest.main()
