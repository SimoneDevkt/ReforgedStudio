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
    """One streaming pass across raw/decompressed data; reserve extra candidates."""
    if not n:
        return []
    pool = set(candidates(max(16, 2*n)))
    for blob in blobs:
        pool.difference_update(hits(blob, pool))
        if len(pool) < n:
            raise ValueError('Fresh UID census exhausted; retry the build')
    return sorted(pool)[:n]
