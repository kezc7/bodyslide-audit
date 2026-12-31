"""Bounded readers for BodySlide position/UV records and Skyrim NIF extra data."""

import struct
from pathlib import Path


def read_tri_strings(path: Path) -> set[str]:
    """Return complete names only. Never score printable runs in vertex data."""
    names = set()
    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            def short():
                return struct.unpack("<H", stream.read(2))[0]

            def name():
                count = stream.read(1)[0]
                raw = stream.read(count)
                if not count or len(raw) != count:
                    raise ValueError("Invalid string")
                return raw.decode("utf-8").strip("\0 ").lower()

            if stream.read(4) != b"PIRT":
                return set()
            for stride in (8, 6):
                if stride == 6 and stream.tell() == size:
                    break
                for _ in range(short()):
                    names.add(name())
                    for _ in range(short()):
                        names.add(name())
                        stream.seek(4, 1)
                        count = short()
                        if stream.seek(stride * count, 1) > size:
                            return set()
            if stream.tell() != size:
                return set()
        return names
    except (IndexError, OSError, ValueError, struct.error):
        return set()


def bodytri_links(path: Path) -> set[str] | None:
    """None means unsupported or malformed. An empty set means no attached BODYTRI."""
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            def u32():
                return struct.unpack("<I", f.read(4))[0]

            def count():
                n = u32()
                if n > 100000:
                    raise ValueError("Excessive count")
                return n

            def string():
                n = count()
                if n > 4096:
                    raise ValueError("Invalid string length")
                raw = f.read(n)
                if len(raw) != n:
                    raise ValueError("Short read")
                return raw.decode("utf-8", "replace").strip("\0 ")

            if not f.readline(128).startswith(b"Gamebryo File Format"):
                return None
            version, endian, user, blocks, bs = struct.unpack("<IBIII", f.read(17))
            if (version, endian, user) != (0x14020007, 1, 12) or bs not in (83, 100):
                return None
            if not 0 < blocks <= 100000:
                return None
            for _ in range(3):
                f.read(f.read(1)[0])
            types = [string() for _ in range(struct.unpack("<H", f.read(2))[0])]
            kinds = [types[i[0]] for i in struct.iter_unpack("<H", f.read(blocks * 2))]
            sizes = [n[0] for n in struct.iter_unpack("<I", f.read(blocks * 4))]
            ns = count()
            u32()
            strings = [string() for _ in range(ns)]
            f.seek(4 * count(), 1)
            offset = f.tell()
            if len(kinds) != blocks or len(sizes) != blocks or offset + sum(sizes) > size:
                return None
            attached = set()
            links = {}
            for index, (kind, length) in enumerate(zip(kinds, sizes)):
                if kind == "NiStringExtraData":
                    if length < 8:
                        return None
                    f.seek(offset)
                    key, value = u32(), u32()
                    if key < ns and strings[key].upper() == "BODYTRI":
                        links[index] = strings[value]
                elif kind.endswith(("Node", "TriShape", "TriStrips")):
                    if length < 8:
                        return None
                    f.seek(offset + 4)
                    n = count()
                    if n > blocks or 8 + n * 4 > length:
                        return None
                    attached.update(u32() for _ in range(n))
                offset += length
            return {links[i] for i in attached if i in links}
    except (IndexError, OSError, ValueError, struct.error):
        return None
