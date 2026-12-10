"""AC1 DX9 reflection metadata (static PE inspection, no game execution).

Class descriptors use a different marker offset from AC3. Property table order
is not assumed to be FastLoad serialization order, so this is diagnostics only.
"""
import argparse
import json
from pathlib import Path
import struct
import zlib

MARKER=struct.pack('<I',0x7fff7fff)


class PE:
    def __init__(self,data):
        self.data=data
        def u16(p):return struct.unpack_from('<H',data,p)[0]
        def u32(p):return struct.unpack_from('<I',data,p)[0]
        pe=u32(60)
        if data[:2]!=b'MZ' or data[pe:pe+4]!=b'PE\0\0' or u16(pe+24)!=0x10b:
            raise ValueError('Expected a 32-bit PE executable')
        self.base=u32(pe+52);self.sections={}
        p=pe+24+u16(pe+20)
        for _ in range(u16(pe+6)):
            name=data[p:p+8].split(b'\0')[0].decode('ascii','replace')
            _,rva,size,raw=struct.unpack_from('<4I',data,p+8)
            if raw+size>len(data):raise ValueError('PE section outside file')
            self.sections[name]=(rva,raw,size);p+=40
    def offset(self,va,size=1):
        rva=va-self.base
        for sva,raw,n in self.sections.values():
            if sva<=rva and rva+size<=sva+n:
                return raw+rva-sva
        return None
    def string(self,va):
        p=self.offset(va)
        if p is None:return None
        q=self.data.find(b'\0',p,p+256)
        if q<=p:return None
        s=self.data[p:q]
        return s.decode('ascii') if all(32<=x<127 for x in s) else None


def scan(exe):
    """Return verified descriptor framing and raw property-table metadata.

    Offsets measured on the supplied Director's Cut DX9 image, with class
    name CRC32 verification. This does not infer a full binary codec.
    """
    pe=PE(Path(exe).read_bytes());b=pe.data
    _,lo,n=pe.sections['.data'];hi=lo+n;types={};pos=lo;rejected=0
    while True:
        k=b.find(MARKER,pos,hi)
        if k<0:break
        pos=k+1;p=k-68
        if p%4 or p-32<lo:continue
        name_va,base,h,size,flags=struct.unpack_from('<5I',b,p)
        name=pe.string(name_va)
        if not name or zlib.crc32(name.encode('ascii'))!=h:continue
        table,count=struct.unpack_from('<II',b,p-32)
        if count>4096 or (count and pe.offset(table,count*32) is None):
            rejected+=1;continue
        if h in types:raise ValueError(f'Duplicate AC1 descriptor 0x{h:08x}')
        props=[]
        if count:
            o=pe.offset(table,count*32)
            for i in range(count):
                f,nh,oh,tw,bitpos,getter,setter,zero=struct.unpack_from('<8I',b,o+32*i)
                props.append(dict(flags=f,name_hash=nh,object_hash=oh,type_word=tw,
                                  bit_position=bitpos,serialized=bool(f&0x02000000)))
        types[h]=dict(name=name,base=base,instance_size=size,flags=flags,
                      file_offset=p-32,properties=props)
    if not types:raise ValueError('No AC1 reflection descriptors found')
    return dict(descriptors=len(types),rejected=rejected,
                property_records=sum(len(t['properties']) for t in types.values()),types=types)


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('exe');ap.add_argument('--out')
    a=ap.parse_args();d=scan(a.exe)
    if a.out:
        with open(a.out,'x',encoding='utf-8') as f:json.dump(d,f,indent=2)
    print(json.dumps({k:v for k,v in d.items() if k!='types'},indent=2))


if __name__=='__main__':main()
