import numpy as np

from src.voice.audio import PhoneDownlink, PhoneUplink, ulaw_decode, ulaw_encode


def sine(freq, rate, seconds, amplitude=10000):
    t = np.arange(int(rate * seconds)) / rate
    return (amplitude * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def rms_db(pcm):
    return 20 * np.log10(np.sqrt(np.mean(pcm.astype(np.float64) ** 2)) + 1e-9)


def max_abs_second_difference(pcm):
    return np.abs(np.diff(pcm.astype(np.int64), n=2)).max()


def downlink_bytes(pcm, frame_ms):
    downlink = PhoneDownlink()
    step = 24 * frame_ms
    out = []
    for i in range(0, len(pcm), step):
        downlink.push(pcm[i : i + step].tobytes())
        out.extend(downlink.pop_frames())
    return b"".join(out)


def decoded_uplink(pcm, frame_ms):
    uplink = PhoneUplink()
    step = 8 * frame_ms
    out = []
    for i in range(0, len(pcm), step):
        out.append(uplink.process(ulaw_encode(pcm[i : i + step])))
    out.append(uplink.flush())
    return np.frombuffer(b"".join(out), dtype=np.int16)


def test_ulaw_roundtrip_error_bounded():
    pcm = np.arange(-32768, 32768, 7, dtype=np.int16)
    err = np.abs(ulaw_decode(ulaw_encode(pcm)).astype(int) - pcm)
    assert (err <= np.maximum(16, np.abs(pcm.astype(int)) // 16)).all()


def test_ulaw_known_codes():
    assert ulaw_encode(np.array([0], np.int16)) == b"\xff" and ulaw_decode(b"\x00")[0] == -32124


def test_downlink_level_and_alias_rejection():
    tone = sine(1000, 24000, 1.0)
    alias = sine(9000, 24000, 1.0)
    out = ulaw_decode(downlink_bytes(tone, 20))
    assert abs(rms_db(out) - rms_db(tone)) < 1.0
    assert rms_db(ulaw_decode(downlink_bytes(alias, 20))) < rms_db(tone) - 40


def test_no_click_at_frame_boundaries():
    out = decoded_uplink(sine(440, 8000, 1.0), frame_ms=20)
    assert max_abs_second_difference(out) < 3 * max_abs_second_difference(sine(440, 16000, 1.0))


def test_uplink_rate_and_length():
    out = decoded_uplink(sine(440, 8000, 1.0), frame_ms=20)
    assert abs(len(out) - 16000) <= 64
