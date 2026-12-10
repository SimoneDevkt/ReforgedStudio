"""AC1's collision lookup tree (Havok MOPP code).

The tests and the leaves are those of the later games (ac3editor/mopp.py). The long jump isn't: the code is in pages of
512 bytes (padded with 0xCD) and 0x0C hi lo goes to the start of a page. The later games' absolute 0x70 doesn't exist:
AC1 never leaves it (the freeze of the first large models). Measured on Masyaf's and Damascus' shapes: with this, every
tree can be followed to its end.
"""
import numpy as np

from ac3editor import mopp

PAGE = 512
JUMP = 0x0c


def _leaf(t):
    return bytes([0x30+t]) if t < 32 else bytes([0x50, t]) if t < 256 else bytes([0x51, t >> 8, t & 255])


def build(verts, tris, slack=1):
    """-> (code, (x, y, z, scale)). A median-split tree over the triangles' boxes, every limit `slack` cells wide."""
    offset, scale = mopp.grid(verts)
    c = mopp.cells(verts, offset, scale)
    tris = np.asarray(tris)
    if not 0 < len(tris) < 65536:
        raise ValueError('Unsupported triangle count')
    tlo, thi = c[tris].min(1), c[tris].max(1)
    mid = (tlo+thi)/2.0
    pages = [None]                              # (the first one is the root's)

    # code: [(bytes, page it jumps to or None)...] is kept as bytes + [(position of hi lo, page)]
    def out_of_line(code):
        pages.append(code)
        return bytes([JUMP, 0, 0]), [(1, len(pages)-1)]

    def node(ids, box):
        lo = np.maximum(tlo[ids].min(0)-slack, 0)
        hi = np.minimum(thi[ids].max(0)+slack, 255)
        head = b''.join(bytes([0x26+a, int(lo[a]), int(hi[a])]) for a in (2, 1, 0)
                        if lo[a] > box[0][a] or hi[a] < box[1][a])
        box = (np.maximum(box[0], lo), np.minimum(box[1], hi))
        if len(ids) == 1:
            return head+_leaf(int(ids[0])), []
        spread = mid[ids].max(0)-mid[ids].min(0)
        a = int(np.argmax(spread))
        order = ids[np.argsort(mid[ids][:, a], kind='stable')]
        left, right = order[:len(order)//2], order[len(order)//2:]
        la, rb = 255, 0                         # (nothing to separate them by: both)
        if spread[a] > 0:
            la = int(min(thi[left][:, a].max()+slack, 255))
            rb = int(max(tlo[right][:, a].min()-slack, 0))
        lbox, rbox = (box[0].copy(), box[1].copy()), (box[0].copy(), box[1].copy())
        lbox[1][a] = min(lbox[1][a], la)
        rbox[0][a] = max(rbox[0][a], rb)
        L, R = node(left, lbox), node(right, rbox)
        if len(L[0]) > 255:                     # (the split's own jump is one byte)
            L = out_of_line(L)
        if len(head)+4+len(L[0])+len(R[0]) > PAGE:
            R = out_of_line(R)
        at = len(head)+4
        code = head+bytes([0x10+a, la, rb, len(L[0])])+L[0]+R[0]
        return code, [(p+at, n) for p, n in L[1]]+[(p+at+len(L[0]), n) for p, n in R[1]]

    pages[0] = node(np.arange(len(tris)), (np.zeros(3, int), np.full(3, 255)))
    if len(pages) > 65535:
        raise ValueError('Collision too large for AC1')
    out = bytearray()
    for code, jumps in pages:
        b = bytearray(code)
        for p, n in jumps:
            b[p:p+2] = n.to_bytes(2, 'big')
        if len(b) > PAGE:
            raise ValueError('Collision page overflow')
        out += b+b'\xcd'*(PAGE-len(b))
    return bytes(out), (float(offset[0]), float(offset[1]), float(offset[2]), float(scale))


def triangles(code):
    """Every triangle the code leads to, following all branches; ValueError on code AC1 doesn't know."""
    found, stack, steps = [], [(0, 0)], 0
    word = lambda i: code[i] << 8 | code[i+1]
    while stack:
        i, t = stack.pop()
        while True:
            steps += 1
            if i >= len(code) or steps > 4000000:
                raise ValueError('Broken MOPP code')
            op = code[i]
            if 0x30 <= op < 0x50:
                found.append(op-0x30+t); break
            if op == 0x50:
                found.append(code[i+1]+t); break
            if op == 0x51:
                found.append(word(i+1)+t); break
            if 1 <= op <= 4:
                i += 4
            elif op == 5:
                i += 2+code[i+1]
            elif op == 6:
                i += 3+word(i+1)
            elif op == 9:
                t += code[i+1]; i += 2
            elif op == 0x0a:
                t += word(i+1); i += 3
            elif op == JUMP:
                i = PAGE*word(i+1)
            elif 0x10 <= op <= 0x1c:
                stack.append((i+4+code[i+3], t)); i += 4
            elif 0x20 <= op <= 0x22:
                stack.append((i+3+code[i+2], t)); i += 3
            elif 0x23 <= op <= 0x25:
                stack.append((i+7+word(i+5), t)); i += 7+word(i+3)
            elif 0x26 <= op <= 0x28:
                i += 3
            else:
                raise ValueError(f'Unknown MOPP code 0x{op:02x}')
    return found
