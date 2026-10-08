from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class VoicePrice:
    input_audio: float
    input_text: float
    output_audio: float
    output_text: float


VOICE_PRICES: dict[str, VoicePrice] = {
    "gemini-3.1-flash-live-preview": VoicePrice(
        input_audio=3.00, input_text=0.75, output_audio=12.00, output_text=4.50
    ),
    "gemini-2.5-flash-native-audio-preview-09-2025": VoicePrice(
        input_audio=3.00, input_text=0.50, output_audio=12.00, output_text=2.00
    ),
}

_KINDS = ("input_audio", "input_text", "output_audio", "output_text")


def _price_for(model: str) -> VoicePrice:
    known = VOICE_PRICES.get(model)
    if known is not None:
        return known
    return VoicePrice(**{kind: max(getattr(price, kind) for price in VOICE_PRICES.values()) for kind in _KINDS})


def estimate_cost_usd(model: str, tokens: dict[str, int]) -> float:
    price = _price_for(model)
    return sum(int(tokens.get(kind, 0)) * getattr(price, kind) for kind in _KINDS) / 1_000_000
