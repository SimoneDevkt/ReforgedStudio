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


class MoppTests(unittest.TestCase):
    def test_tree_reaches_every_triangle_in_pages(self):
        import ac1_mopp as A
        rng=np.random.default_rng(3)
        for n in (1,2,40,300,3000):
            v=(rng.random((3*n,3))*.4+np.repeat(rng.random((n,1,3))*30,3,1).reshape(-1,3)).astype('f4');t=np.arange(3*n).reshape(-1,3)
            code,_=A.build(v,t)
            self.assertEqual(len(code)%512,0)
            self.assertEqual(sorted(A.triangles(code)),list(range(n)))
        with self.assertRaises(ValueError):A.triangles(bytes([0x70,0,0,0,0]))

    @unittest.skipUnless(os.environ.get('AC1_PARADISE_ARCHIVE'),'AC1 fixture required')
    def test_stock_trees_can_be_followed(self):
        import ac1_mopp as A, ac1_native as N
        n=0
        for _,rr in N.read_records(os.environ['AC1_PARADISE_ARCHIVE']):
            for r in rr:
                if r.kind==N.H('MeshShape'):
                    p=13+16*N.u32(r.body,9);m=N.u32(r.body,p);found=A.triangles(r.body[p+4:p+4+m])
                    k=N.u32(r.body,p+4+m+16)//3
                    self.assertTrue(set(found)<=set(range(k)),r.name);n+=1
        self.assertGreater(n,100)


class IdTests(unittest.TestCase):
    def test_fresh_ids_are_unused(self):
        import os as _os
        from sp_edit_ids import fresh_pool
        blob=_os.urandom(1<<20)
        ids=fresh_pool(300,[blob])
        self.assertEqual((len(set(ids)),len(ids)),(300,300))
        for u in ids:self.assertNotIn(u,blob)
        taken=b''.join(ids[:50])
        with patch('sp_edit_ids.secrets.randbelow',side_effect=[int.from_bytes(ids[0],'little')-0x60000000]+list(range(0x100,0x100*500,0x100))):
            again=fresh_pool(20,[taken])
        self.assertFalse(set(again)&set(ids[:50]))


class CellTests(unittest.TestCase):
    def test_pick_cell(self):
        import ac1_cells as C
        b={'small':(0,0,10,10),'east':(10,0,20,10),'big':(0,0,40,40),'root':(0,0,80,80)}
        self.assertEqual(C.pick_cell('small',(5,5),b),'small')
        self.assertEqual(C.pick_cell('small',(15,5),b),'east')       # same level
        self.assertEqual(C.pick_cell('small',(30,30),b),'big')       # none there: the next larger
        self.assertEqual(C.pick_cell('big',(50,50),b),'root')
        with self.assertRaises(ValueError):C.pick_cell('small',(-1,0),b)

    def test_rows_are_in_the_order_the_game_asks_for_them(self):
        import struct, ac1_cells as C, ac1_native as N
        u=lambda n:struct.pack('<I',n)
        def row(kind,n,*names):
            tail=struct.pack('<I',len(names))+b''.join(map(u,names)) if kind=='GridCellDataBlock' else b'\x01'.join([b'',*map(u,names)])
            body=bytes(1)+struct.pack('<II',n,N.H(kind))+tail
            return N.Row(n,N.H(kind),'x',body,struct.pack('<III',N.H(kind),len(body)-1,1)+b'x'+body)
        S=[0x10000000+x for x in range(100)]
        # two objects; the first one's Material is asked for before the second one's LODSelector's
        rr=[row('GridCellDataBlock',S[99],S[10],S[30]),row('Entity',S[10],S[50]),row('Entity',S[30],S[40]),
            row('LODSelector',S[50],S[60]),row('LODSelector',S[40],S[41]),row('Material',S[60]),row('Material',S[41])]
        self.assertEqual(C.load_order(rr),rr)
        same=C.edit_rows(rr)
        self.assertEqual([s for s,_ in same],[r.serial for r in rr])
        new=row('Entity',S[20],S[70],S[41])
        out=C.edit_rows(rr,(),[(new.serial,new.raw,u(S[20]))],[row('LODSelector',S[70],S[71]),row('Material',S[71])])
        self.assertEqual([s-S[0] for s,_ in out],[99,10,20,30,50,70,41,40,60,71])
        # without the second object, nothing asks for its resources
        out=C.edit_rows(rr,{u(S[30])})
        self.assertEqual([s-S[0] for s,_ in out],[99,10,50,60])
        grid=N.rows([struct.pack('<HII',1,S[99],len(out[0][1])),out[0][1]])[0]
        self.assertEqual(N.cell_objects(grid),[u(S[10])])

    @unittest.skipUnless(os.environ.get('AC1_PARADISE_ARCHIVE'),'AC1 fixture required')
    def test_load_order_of_stock_cells(self):
        import ac1_cells as C, ac1_native as N
        src=os.environ['AC1_PARADISE_ARCHIVE'];b=P.ac1_grid(src);n=0
        for rec,rr in N.read_records(src):
            if rec.name in b:
                self.assertEqual([r.serial for r in C.load_order(rr)],[r.serial for r in rr],rec.name);n+=1
        self.assertGreater(n,100)


class FarTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('AC1_MASYAF_ARCHIVE') and os.environ.get('AC1_TEST_EXE'),'AC1 Masyaf required')
    def test_copy_and_move_to_another_cell(self):
        import ac1_native as N, ac1_build as B, ac1_cells as C
        from ac1_reflection import scan
        src=Path(os.environ['AC1_MASYAF_ARCHIVE']);exe=Path(os.environ['AC1_TEST_EXE']);before=B.digest(src)
        cat=C.Catalog(src);known={h:t['name'] for h,t in scan(exe)['types'].items()};ok=B.eligible(src,known_types=known)
        pick=[]
        for rec,rr in N.read_records(src):
            for r in rr:
                if r.uid not in ok or rec.name not in cat.bounds or len(pick)>1:continue
                m=N.matrix(r.body);m[3,0]+=100
                try:tc=C.pick_cell(rec.name,m[3],cat.bounds)
                except ValueError:continue
                if tc!=rec.name and cat.closure(r,tc):pick.append((r,m,tc))
        (c,cm,ct),(v,vm,vt)=pick
        with tempfile.TemporaryDirectory() as td:
            res=B.build(dict(archive=str(src),copies=[dict(uid=c.uid.hex(),matrix=cm.ravel().tolist())],moves=[dict(uid=v.uid.hex(),matrix=vm.ravel().tolist())]),td,exe=exe)
            new=bytes.fromhex(res['created'][0]);out=C.Catalog(res['dest']);seen={}
            for rec,rr in N.read_records(res['dest']):
                ids=None
                for r in rr:
                    if r.kind==N.H('GridCellDataBlock') and rec.name in cat.bounds:
                        ids=N.cell_objects(r);k=[N.u32(x,0) for x in ids];self.assertEqual(k,sorted(k))
                    if r.uid in (new,v.uid):
                        self.assertNotIn(r.uid,seen);seen[r.uid]=rec.name;self.assertIn(r.uid,ids)
                        np.testing.assert_array_equal(N.matrix(r.body),cm if r.uid==new else vm)
                        self.assertEqual(out.closure(r,rec.name),[])   # nothing missing there any more
            self.assertEqual(seen,{new:ct,v.uid:vt})
        self.assertEqual(B.digest(src),before)


if __name__=='__main__':unittest.main()
