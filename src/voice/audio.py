import numpy as np
import soxr

_BIAS = 0x84
ULAW_SILENCE = b"\xff"
_CLIP = 32635


def _build_decode_table() -> np.ndarray:
    inverted = (~np.arange(256, dtype=np.int32)) & 0xFF
    sign = inverted & 0x80
    exponent = (inverted >> 4) & 0x07
    mantissa = inverted & 0x0F
    magnitude = (((mantissa << 3) + _BIAS) << exponent) - _BIAS
    return np.where(sign != 0, -magnitude, magnitude).astype(np.int16)


def _build_encode_table() -> np.ndarray:
    pcm = np.arange(-32768, 32768, dtype=np.int32)
    sign = (pcm < 0).astype(np.int32) << 7
    magnitude = np.minimum(np.abs(pcm), _CLIP) + _BIAS
    exponent = np.floor(np.log2(magnitude >> 7)).astype(np.int32)
    mantissa = (magnitude >> (exponent + 3)) & 0x0F
    return ((~(sign | (exponent << 4) | mantissa)) & 0xFF).astype(np.uint8)


_DECODE_TABLE = _build_decode_table()
_ENCODE_TABLE = _build_encode_table()


def ulaw_decode(data: bytes) -> np.ndarray:
    return _DECODE_TABLE[np.frombuffer(data, dtype=np.uint8)]


def ulaw_encode(pcm: np.ndarray) -> bytes:
    indices = pcm.astype(np.int32) + 32768
    return _ENCODE_TABLE[indices].tobytes()


class StreamResampler:
    def __init__(self, in_rate: int, out_rate: int):
        self._stream = soxr.ResampleStream(in_rate, out_rate, 1, dtype="int16", quality="HQ")

    def process(self, pcm: np.ndarray) -> np.ndarray:
        return self._stream.resample_chunk(np.ascontiguousarray(pcm, dtype=np.int16), last=False)

    def flush(self) -> np.ndarray:
        return self._stream.resample_chunk(np.zeros(0, dtype=np.int16), last=True)


class PhoneUplink:
    def __init__(self):
        self._resampler = StreamResampler(8000, 16000)

    def process(self, ulaw: bytes) -> bytes:
        return self._resampler.process(ulaw_decode(ulaw)).tobytes()

    def flush(self) -> bytes:
        return self._resampler.flush().tobytes()


class PhoneDownlink:
    FRAME_BYTES = 160

    def __init__(self):
        self._resampler = StreamResampler(24000, 8000)
        self._buffer = bytearray()

    def push(self, pcm24k: bytes) -> None:
        samples = np.frombuffer(pcm24k[: len(pcm24k) // 2 * 2], dtype=np.int16)
        self._buffer += ulaw_encode(self._resampler.process(samples))

    def pop_frames(self) -> list[bytes]:
        count = len(self._buffer) // self.FRAME_BYTES
        frames = [bytes(self._buffer[i * self.FRAME_BYTES : (i + 1) * self.FRAME_BYTES]) for i in range(count)]
        del self._buffer[: count * self.FRAME_BYTES]
        return frames

    def finish(self) -> list[bytes]:
        self._buffer += ulaw_encode(self._resampler.flush())
        self._resampler = StreamResampler(24000, 8000)
        partial = len(self._buffer) % self.FRAME_BYTES
        if partial:
            self._buffer += ULAW_SILENCE * (self.FRAME_BYTES - partial)
        return self.pop_frames()

    def clear(self) -> None:
        self._buffer.clear()
        self._resampler = StreamResampler(24000, 8000)
