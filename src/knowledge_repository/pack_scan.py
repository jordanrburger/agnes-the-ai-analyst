from __future__ import annotations

import zlib

OFS_DELTA = 6
REF_DELTA = 7
_CHUNK = 16 * 1024
_OUTPUT_STEP = 256 * 1024
_STRUCTURE_FLOOR = 128 * 1024 * 1024
BLOB = 3
_HASH_BYTES = 20


class PackRefused(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _varint(data: memoryview, pos: int) -> tuple[int, int]:
    value, shift = 0, 0
    while True:
        if pos >= len(data):
            raise PackRefused("malformed")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return value, pos
        if shift > 63:
            raise PackRefused("malformed")


def _object_header(data: memoryview, pos: int) -> tuple[int, int, int]:
    if pos >= len(data):
        raise PackRefused("malformed")
    byte = data[pos]
    pos += 1
    kind = (byte >> 4) & 7
    size, shift = byte & 0x0F, 4
    while byte & 0x80:
        if pos >= len(data) or shift > 63:
            raise PackRefused("malformed")
        byte = data[pos]
        pos += 1
        size |= (byte & 0x7F) << shift
        shift += 7
    if kind == OFS_DELTA:
        while True:
            if pos >= len(data):
                raise PackRefused("malformed")
            byte = data[pos]
            pos += 1
            if not byte & 0x80:
                break
    elif kind == REF_DELTA:
        pos += _HASH_BYTES
    return kind, size, pos


def _inflate(data: memoryview, pos: int, declared: int, budget: int) -> tuple[int, bytes, int]:
    inflater = zlib.decompressobj()
    produced = 0
    head = b""
    while not inflater.eof:
        chunk = data[pos : pos + _CHUNK]
        if not chunk:
            raise PackRefused("malformed")
        pending: bytes | memoryview = chunk
        while pending and not inflater.eof:
            try:
                out = inflater.decompress(pending, _OUTPUT_STEP)
            except zlib.error as exc:
                raise PackRefused("malformed") from exc
            produced += len(out)
            if produced > declared or produced > budget:
                raise PackRefused("malformed" if produced > declared else "too_large")
            if len(head) < 32:
                head += out[: 32 - len(head)]
            pending = inflater.unconsumed_tail
        pos += len(chunk) - len(inflater.unused_data) if inflater.eof else len(chunk)
    return produced, head, pos


def check_pack(pack: bytes | memoryview, *, max_object_bytes: int, max_inflated_bytes: int) -> None:
    data = memoryview(pack)
    if len(data) < 12 or bytes(data[:4]) != b"PACK":
        raise PackRefused("malformed")
    count = int.from_bytes(data[8:12], "big")
    pos = 12
    budget = max_inflated_bytes
    structure_limit = max(max_object_bytes, _STRUCTURE_FLOOR)
    for _ in range(count):
        kind, size, pos = _object_header(data, pos)
        if size > (max_object_bytes if kind == BLOB else structure_limit):
            raise PackRefused("too_large")
        produced, head, pos = _inflate(data, pos, size, budget)
        budget -= produced
        if kind in (OFS_DELTA, REF_DELTA):
            view = memoryview(head)
            _, cursor = _varint(view, 0)
            result, _ = _varint(view, cursor)
            if result > structure_limit:
                raise PackRefused("too_large")
