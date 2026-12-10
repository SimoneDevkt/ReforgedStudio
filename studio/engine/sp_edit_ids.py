"""Conservative UID allocation and reference census for native SP cell edits.
Search serialized bytes, not just top-level identities: false positives reject
an edit, rather than overlooking a reference in an unknown object.
"""
import secrets
import struct


def candidates(n, excluded=()):
    taken = set(excluded); result = []
    # Separate randomized allocation for each build. This is a prototype range,
    # not a claim that the engine reserves these IDs for mods.
    while len(result) < n:
        uid = struct.pack('<I', 0x60000000 + secrets.randbelow(0x1fffffff))
        if uid not in taken:
            taken.add(uid); result.append(uid)
    return result


def hits(data, patterns):
    return {p for p in patterns if p in data}


def fresh_pool(n, blobs):
    """n unused UIDs, after one pass over the raw / decompressed data. They come in blocks of 255 that share their
    three high bytes: one search of the data per block, however many are needed."""
    if not n:
        return []
    blocks = {}
    while len(blocks) < n // 64 + 2:
        top = struct.pack('<I', 0x60000000 + secrets.randbelow(0x1fffffff))[1:]
        blocks[top] = set(range(1, 256))
    for blob in blobs:
        for top, low in blocks.items():
            p = blob.find(top)
            while p >= 0:
                if p:
                    low.discard(blob[p-1])
                p = blob.find(top, p+1)
    pool = [bytes([x]) + top for top, low in blocks.items() for x in sorted(low)]
    if len(pool) < n:
        raise ValueError('Fresh UID census exhausted; retry the build')
    return sorted(pool[:n])
