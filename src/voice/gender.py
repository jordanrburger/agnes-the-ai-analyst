from __future__ import annotations

FEMALE_VOICES = frozenset(
    {
        "kore",
        "aoede",
        "leda",
        "zephyr",
        "callirrhoe",
        "autonoe",
        "despina",
        "erinome",
        "laomedeia",
        "achernar",
        "gacrux",
        "pulcherrima",
        "vindemiatrix",
        "sulafat",
    }
)
MALE_VOICES = frozenset(
    {
        "puck",
        "charon",
        "fenrir",
        "orus",
        "enceladus",
        "iapetus",
        "umbriel",
        "algieba",
        "algenib",
        "rasalgethi",
        "alnilam",
        "schedar",
        "achird",
        "zubenelgenubi",
        "sadachbia",
        "sadaltager",
    }
)


def voice_gender(voice_name: str | None) -> str:
    key = str(voice_name or "").strip().lower()
    if key in FEMALE_VOICES:
        return "female"
    if key in MALE_VOICES:
        return "male"
    return "neutral"
