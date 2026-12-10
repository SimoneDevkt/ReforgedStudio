"""Library placement regression tests with optional user-owned archives."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
for p in (ROOT,ROOT/'forgelib',ROOT/'forgelib'/'maps',ROOT/'studio'/'engine'):
    sys.path.insert(0,str(p))
import native_placement as P

class PlacementTests(unittest.TestCase):
    def test_grid_and_matrix(self):
        ids=[i.to_bytes(4,'little') for i in range(1,6)]
        cells=P.grid_bounds((32,-64,-64,2),2,ids)
        self.assertEqual(cells[3][1],(-32,-32,0,0))
        self.assertEqual(cells[4][1],(-64,-64,0,0))
        self.assertEqual(P.match_records(cells,{'Cell00003_DataBlock':ids[3]}),{'Cell00003_DataBlock':cells[3][1]})
        old=np.eye(4);old[3,:3]=[-50,-50,0];new=old.copy();new[3,0]+=10
        np.testing.assert_allclose(P.placement_matrix(old,new.ravel(),cells[4][1]),new)
        new[3,0]=1
        with self.assertRaisesRegex(ValueError,'outside'):P.placement_matrix(old,new.ravel(),cells[4][1])
        new=old.copy();new[0,0]=2
        with self.assertRaisesRegex(ValueError,'scale'):P.placement_matrix(old,new.ravel(),cells[4][1])
        with self.assertRaises(ValueError):P.match_records(cells,{'Cell00003_DataBlock':ids[0]})

    def test_reject_foreign_and_generated(self):
        a='map.forge';m=np.eye(4).ravel().tolist()
        for place in (dict(key='other.forge|12345678',matrix=m),dict(key=a+'|12345678',matrix=m,climb='generated'),dict(key='prim:box',matrix=m),dict(key=a+'|12345678',matrix=m,solid=False)):
            with self.assertRaises(ValueError):P.native_keys([place],a)

    @unittest.skipUnless(os.environ.get('AC1_PARADISE_ARCHIVE') and os.environ.get('AC1_TEST_EXE'),'AC1 fixture required')
    def test_ac1_library_placement(self):
        import ac1_native as N, ac1_build as B
        src=Path(os.environ['AC1_PARADISE_ARCHIVE']);exe=Path(os.environ['AC1_TEST_EXE']);before=B.digest(src)
        uid=bytes.fromhex('b297c610')
        row=next(r for _,rs in N.read_records(src) for r in rs if r.uid==uid)
        m=N.matrix(row.body);m[3,0]-=4
        m[:3,:3]=m[:3,:3]@np.array([[0,1,0],[-1,0,0],[0,0,1]],dtype='f4')
        with tempfile.TemporaryDirectory() as td:
            result=B.build(dict(archive=str(src),places=[dict(key=str(src)+'|5cea1b01#'+uid.hex(),matrix=m.ravel().tolist(),solid=True,climb='native')]),td,exe=exe)
            self.assertTrue(result['verified']);self.assertEqual(result['unchanged_records'],121)
            self.assertEqual(result['placed'],result['created']);self.assertEqual(len(result['placed']),1)
            new=bytes.fromhex(result['placed'][0]);found=[]
            for rec,rows in N.read_records(result['dest']):
                for r in rows:
                    if r.uid==new:
                        found.append(r);self.assertEqual(rec.name,'Cell00118_DataBlock')
                        self.assertIn(new,N.cell_objects(next(g for g in rows if g.kind==N.H('GridCellDataBlock'))))
                        np.testing.assert_allclose(N.matrix(r.body),m)
                        self.assertEqual(r.body[226:230],row.body[226:230])
            self.assertEqual(len(found),1);self.assertEqual(B.digest(src),before)

    @unittest.skipUnless(os.environ.get('ACR_TEST_ARCHIVE') and os.environ.get('ACR_TEST_EXE'),'ACR fixture required')
    def test_acr_library_placement(self):
        import acr_sp_edit as E
        src=Path(os.environ['ACR_TEST_ARCHIVE']);schema=E.schema_for(os.environ['ACR_TEST_EXE']);before=E.digest(src)
        census=E.survey(src,schema);uid=bytes.fromhex('0f40431d')
        m=np.frombuffer(census['allowed'][uid][3],'<f4').copy().reshape(4,4);m[3,0]+=5
        md=E.M.load(str(src));e=next(e for e in md.entities if e.uid==uid)
        with tempfile.TemporaryDirectory() as td, patch.object(E.acrlib,'root',return_value=None):
            dest=Path(td)/src.name;details={}
            count,changed=E.translate_archive(src,dest,[],schema,places=[dict(key=str(src)+'|'+e.mesh.hex()+'#'+uid.hex(),matrix=m.ravel().tolist(),solid=True,climb='native')],result=details)
            self.assertEqual((count,changed),(348,1));self.assertEqual(details['created'],details['placed'])
            rb=E.survey(dest,schema);new=bytes.fromhex(details['placed'][0]);self.assertEqual(rb['allowed'][new][1],'Cell00463_DataBlock')
            np.testing.assert_array_equal(np.frombuffer(rb['allowed'][new][3],'<f4'),m.ravel());self.assertEqual(E.digest(src),before)

if __name__=='__main__':unittest.main()


class ReachTests(unittest.TestCase):
    def test_reachable(self):
        import native_placement as P
        b={'Cell00001_DataBlock':(0,0,10,10),'Cell00002_DataBlock':(10,0,20,10),'Cell00003_DataBlock':(0,0,20,20)}
        o={b'a':{'Cell00001_DataBlock'},b'b':{'Cell00003_DataBlock'},b'c':{'World'}}
        self.assertEqual(P.reachable([b'a',b'b',b'c'],o,b,'Cell00001_DataBlock'),(True,[]))
        ok,miss=P.reachable([b'a',b'b'],o,b,'Cell00002_DataBlock')
        self.assertEqual((ok,miss),(False,[b'a']))
        self.assertFalse(P.reachable([b'x'],o,b,'Cell00001_DataBlock')[0])


class CrossCellTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('AC1_PARADISE_ARCHIVE') and os.environ.get('AC1_TEST_EXE'),'AC1 fixture required')
    def test_ac1_crosscell_experimental(self):
        import ac1_native as N, ac1_build as B, ac1_sp
        from ac1_reflection import scan
        src=Path(os.environ['AC1_PARADISE_ARCHIVE']);exe=Path(os.environ['AC1_TEST_EXE']);before=B.digest(src)
        known={h:t['name'] for h,t in scan(exe)['types'].items()}
        allowed=B.eligible(src,known_types=known);bounds=P.ac1_grid(src);owners=P.resource_owners(src)
        cache,_=ac1_sp.scope_cache(str(src),str(exe),'xcell-test');md=N.load(src,cache,log=lambda *a:None)
        hit=None
        for e in md.entities:
            if hit or e.uid not in allowed or e.group or not e.mesh or e.record not in bounds:continue
            for dx,dy in ((8,0),(-8,0),(0,8),(0,-8),(24,0),(-24,0),(0,24),(0,-24),(64,0),(-64,0)):
                m=np.asarray(e.matrix,dtype=np.float64).reshape(4,4).copy();m[3,0]+=dx;m[3,1]+=dy
                opts=P.cross_options(dict(matrix=m.ravel().tolist()),e.mesh,e.uid,md,allowed,bounds,owners)
                if opts:hit=(e,m,opts[0][4]);break
        self.assertIsNotNone(hit,'no reachable cross-cell candidate found')
        e,m,cell=hit
        with patch.dict(os.environ,{'REFORGED_AC1_CROSSCELL':'1'}),tempfile.TemporaryDirectory() as td:
            result=B.build(dict(archive=str(src),places=[dict(key=str(src)+'|'+e.mesh.hex()+'#'+e.uid.hex(),matrix=m.ravel().tolist(),solid=True,climb='native')]),td,exe=exe)
            self.assertTrue(result['verified']);self.assertEqual(len(result['placed']),1)
            new=bytes.fromhex(result['placed'][0]);where=[]
            for rec,rows in N.read_records(result['dest']):
                for r in rows:
                    if r.uid==new:
                        where.append(rec.name)
                        self.assertIn(new,N.cell_objects(next(g for g in rows if g.kind==N.H('GridCellDataBlock'))))
            self.assertEqual(where,[cell]);self.assertNotEqual(cell,e.record)
            print('crosscell',e.record,'->',cell)
        self.assertEqual(B.digest(src),before)
