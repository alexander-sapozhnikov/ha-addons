"""Reader for Supertonic .sacc accent dictionaries.

The format is documented in davnozdu/supertonic-dictionaries:

    Header (28 bytes):
      0:  magic           u8[4]  = b"SACC"
      4:  version         u32    = 1
      8:  entry_count     u32
     12:  offsets_offset  u64
     20:  data_offset     u64

    Offsets table: entry_count * u32, relative to data_offset.
    Data entry:    u16 key_len, u16 value_len, key UTF-8, value UTF-8.

Only lookup() is needed by the TTS server.
"""

from __future__ import annotations

import mmap
import struct
from pathlib import Path

_HEADER = struct.Struct("<4sIIQQ")
_ENTRY_HEADER = struct.Struct("<HH")


class SaccDictionary:
    """Memory-mapped, read-only accent dictionary."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._file = self.path.open("rb")
        self._map = mmap.mmap(self._file.fileno(), 0, access=mmap.ACCESS_READ)

        magic, version, count, offsets_offset, data_offset = _HEADER.unpack_from(
            self._map, 0
        )
        if magic != b"SACC" or version != 1:
            self.close()
            raise ValueError(f"Unsupported accent dictionary: {magic!r} v{version}")

        self.count = count
        self.offsets_offset = offsets_offset
        self.data_offset = data_offset

    def close(self) -> None:
        self._map.close()
        self._file.close()

    def lookup(self, word: str) -> str | None:
        """Return the stressed form of a word, or None if it is unknown."""
        key = word.lower().encode("utf-8")
        data = self._map
        lo = 0
        hi = self.count - 1

        while lo <= hi:
            mid = (lo + hi) // 2
            rel = struct.unpack_from("<I", data, self.offsets_offset + mid * 4)[0]
            pos = self.data_offset + rel
            key_len, value_len = _ENTRY_HEADER.unpack_from(data, pos)
            entry_key = data[pos + 4 : pos + 4 + key_len]

            if entry_key < key:
                lo = mid + 1
            elif entry_key > key:
                hi = mid - 1
            else:
                start = pos + 4 + key_len
                return data[start : start + value_len].decode("utf-8")

        return None

    def __len__(self) -> int:
        return self.count
