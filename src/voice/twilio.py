from __future__ import annotations

import base64
import hashlib
import hmac
import re
from collections.abc import Mapping
from xml.sax.saxutils import escape, quoteattr

import httpx

from app.switches import switch_value

TWILIO_API_BASE = "https://api.twilio.com/2010-04-01/Accounts"
TWILIO_TIMEOUT_S = 10.0
_CALL_SID = re.compile(r"CA[0-9a-fA-F]{32}")


class TwilioError(Exception):
    pass


class TwilioRefused(TwilioError):
    pass


class TwilioUncertain(TwilioError):
    pass


def compute_signature(url: str, params: Mapping[str, str], auth_token: str) -> str:
    payload = url + "".join(key + value for key, value in sorted(params.items()))
    digest = hmac.new(auth_token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def validate_signature(url: str, params: Mapping[str, str], signature: str, auth_token: str) -> bool:
    if not signature or not auth_token:
        return False
    expected = compute_signature(url, params, auth_token)
    return hmac.compare_digest(expected.encode("ascii"), signature.encode("utf-8", "replace"))


SAY_VOICES = {"cs-CZ": "Google.cs-CZ-Wavenet-B", "en-US": "Polly.Joanna-Neural"}
SAY_RATE = "90%"
CHIRP3_HD_PERSONAS = frozenset(
    {
        "Achernar",
        "Achird",
        "Algenib",
        "Algieba",
        "Alnilam",
        "Aoede",
        "Autonoe",
        "Callirrhoe",
        "Charon",
        "Despina",
        "Enceladus",
        "Erinome",
        "Fenrir",
        "Gacrux",
        "Iapetus",
        "Kore",
        "Laomedeia",
        "Leda",
        "Orus",
        "Puck",
        "Pulcherrima",
        "Rasalgethi",
        "Sadachbia",
        "Sadaltager",
        "Schedar",
        "Sulafat",
        "Umbriel",
        "Vindemiatrix",
        "Zephyr",
        "Zubenelgenubi",
    }
)
CHIRP3_HD_LOCALES = frozenset(
    {
        "ar-XA",
        "cmn-CN",
        "nl-NL",
        "en-AU",
        "en-GB",
        "en-IN",
        "en-US",
        "fr-CA",
        "fr-FR",
        "de-DE",
        "hi-IN",
        "id-ID",
        "it-IT",
        "ja-JP",
        "ko-KR",
        "pl-PL",
        "pt-BR",
        "ru-RU",
        "es-ES",
        "es-US",
        "ta-IN",
        "th-TH",
        "tr-TR",
        "vi-VN",
    }
)
_CHIRP3_HD_BY_KEY = {name.lower(): name for name in CHIRP3_HD_PERSONAS}


def chirp3_hd_voice(voice_name: str | None, language: str) -> str | None:
    if not voice_name or language not in CHIRP3_HD_LOCALES:
        return None
    if not switch_value("voice_say_voice_follow_agent"):
        return None
    persona = _CHIRP3_HD_BY_KEY.get(voice_name.strip().lower())
    return f"Google.{language}-Chirp3-HD-{persona}" if persona else None


def _say(text: str, language: str, voice_name: str | None = None) -> str:
    chirp = chirp3_hd_voice(voice_name, language)
    if chirp is not None:
        return f"<Say voice={quoteattr(chirp)} language={quoteattr(language)}>{escape(text)}</Say>"
    voice = SAY_VOICES.get(language)
    if voice is None:
        return f"<Say language={quoteattr(language)}>{escape(text)}</Say>"
    return (
        f"<Say voice={quoteattr(voice)} language={quoteattr(language)}>"
        f"<prosody rate={quoteattr(SAY_RATE)}>{escape(text)}</prosody></Say>"
    )


def twiml_say_hangup(text: str, language: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{_say(text, language)}<Hangup/></Response>'


def twiml_gather(
    action: str,
    *,
    timeout_s: int,
    language: str,
    texts: tuple[str, ...] = (),
    num_digits: int | None = None,
    finish_on_key: str | None = None,
) -> str:
    attrs = {
        "input": "dtmf",
        "timeout": str(timeout_s),
        "action": action,
        "method": "POST",
        "actionOnEmptyResult": "true",
    }
    if num_digits is not None:
        attrs["numDigits"] = str(num_digits)
    if finish_on_key is not None:
        attrs["finishOnKey"] = finish_on_key
    rendered = " ".join(f"{name}={quoteattr(value)}" for name, value in attrs.items())
    says = "".join(_say(text, language) for text in texts)
    return f'<?xml version="1.0" encoding="UTF-8"?><Response><Gather {rendered}>{says}</Gather></Response>'


ENROLMENT_RATE = "70%"
_DIGIT_BREAK = '<break time="600ms"/>'
_REPEAT_BREAK = '<break time="1500ms"/>'
ENROLMENT_SPEECH = {
    "en": {
        "voice": "Polly.Joanna-Neural",
        "language": "en-US",
        "intro": (
            "Hello, this is the {brand} AI system. You asked to link your phone number with {brand}. "
            "Please type these six digits on the page:"
        ),
        "again": "Again:",
        "last": "Once more:",
        "goodbye": "Goodbye.",
    },
    "cs": {
        "voice": "Google.cs-CZ-Wavenet-B",
        "language": "cs-CZ",
        "intro": (
            "Dobrý den, tady systém umělé inteligence {brand}. "
            "Požádali jste o propojení svého telefonního čísla s {brand}. "
            "Zadejte prosím na stránce těchto šest číslic:"
        ),
        "again": "Ještě jednou:",
        "last": "A naposledy:",
        "goodbye": "Na shledanou.",
    },
}


def twiml_enrolment_code(brand: str, code: str, language: str = "en") -> str:
    if not code.isdigit():
        raise ValueError("enrolment_code_must_be_digits")
    speech = ENROLMENT_SPEECH.get(language, ENROLMENT_SPEECH["en"])
    spoken = _DIGIT_BREAK.join(escape(digit) for digit in code)
    intro = escape(speech["intro"].format(brand=brand))
    body = _REPEAT_BREAK.join(
        [
            f"{intro}{_DIGIT_BREAK}{spoken}.",
            f"{escape(speech['again'])}{_DIGIT_BREAK}{spoken}.",
            f"{escape(speech['last'])}{_DIGIT_BREAK}{spoken}.",
            escape(speech["goodbye"]),
        ]
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response><Pause length="1"/>'
        f"<Say voice={quoteattr(speech['voice'])} language={quoteattr(speech['language'])}>"
        f"<prosody rate={quoteattr(ENROLMENT_RATE)}>{body}</prosody></Say><Hangup/></Response>"
    )


def twiml_connect_stream(stream_url: str, parameters: dict[str, str], fallback_text: str, language: str) -> str:
    params = "".join(
        f"<Parameter name={quoteattr(name)} value={quoteattr(value)}/>" for name, value in parameters.items()
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
        f"<Stream url={quoteattr(stream_url)}>{params}</Stream>"
        f"</Connect>{_say(fallback_text, language)}<Hangup/></Response>"
    )


def twiml_say_then_stream(
    spoken: str | tuple[str, ...],
    stream_url: str,
    parameters: dict[str, str],
    fallback_text: str,
    language: str,
    voice_name: str | None = None,
) -> str:
    texts = (spoken,) if isinstance(spoken, str) else spoken
    says = "".join(_say(text, language, voice_name) for text in texts)
    params = "".join(
        f"<Parameter name={quoteattr(name)} value={quoteattr(value)}/>" for name, value in parameters.items()
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f"{says}<Connect><Stream url={quoteattr(stream_url)}>{params}</Stream></Connect>"
        f"{_say(fallback_text, language)}<Hangup/></Response>"
    )


GATHER_SPEECH_TIMEOUT_S = 3
HELLO_SPEECH_END_S = "1"


ANSWER_SPEECH_TIMEOUT_S = 4


def _gather_speech(action: str, language: str, timeout_s: int, speech_end: str = "auto") -> str:
    attrs = {
        "input": "speech",
        "timeout": str(timeout_s),
        "speechTimeout": speech_end,
        "language": language,
        "actionOnEmptyResult": "true",
        "method": "POST",
        "action": action,
    }
    rendered = " ".join(f"{name}={quoteattr(value)}" for name, value in attrs.items())
    return f"<Gather {rendered}/>"


def twiml_listen_first(action: str, language: str) -> str:
    gather = _gather_speech(action, language, GATHER_SPEECH_TIMEOUT_S, HELLO_SPEECH_END_S)
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{gather}</Response>'


def twiml_say_then_listen(spoken: tuple[str, ...], action: str, language: str, voice_name: str | None = None) -> str:
    says = "".join(_say(text, language, voice_name) for text in spoken)
    gather = _gather_speech(action, language, ANSWER_SPEECH_TIMEOUT_S)
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{says}{gather}</Response>'


class TwilioClient:
    def __init__(self, account_sid: str, auth_token: str, *, transport: httpx.BaseTransport | None = None) -> None:
        self._account_sid = account_sid
        self._auth = (account_sid, auth_token)
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=f"{TWILIO_API_BASE}/{self._account_sid}",
            auth=self._auth,
            timeout=TWILIO_TIMEOUT_S,
            transport=self._transport,
        )

    def create_call(
        self,
        *,
        to: str,
        from_: str,
        twiml: str,
        status_callback: str | None = None,
        timeout_s: int | None = None,
        time_limit_s: int | None = None,
    ) -> str:
        data: dict[str, str | list[str]] = {"To": to, "From": from_, "Twiml": twiml}
        if status_callback:
            data["StatusCallback"] = status_callback
            data["StatusCallbackMethod"] = "POST"
            data["StatusCallbackEvent"] = ["initiated", "ringing", "answered", "completed"]
        if timeout_s is not None:
            data["Timeout"] = str(timeout_s)
        if time_limit_s is not None:
            data["TimeLimit"] = str(time_limit_s)
        try:
            with self._client() as client:
                resp = client.post("/Calls.json", data=data)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise TwilioRefused("twilio_create_call_failed: not connected") from exc
        except httpx.HTTPError as exc:
            raise TwilioUncertain(f"twilio_create_call_unknown: {type(exc).__name__}") from exc
        if 400 <= resp.status_code < 500:
            raise TwilioRefused(f"twilio_create_call_failed: HTTP {resp.status_code}")
        if resp.status_code not in (200, 201):
            raise TwilioUncertain(f"twilio_create_call_unknown: HTTP {resp.status_code}")
        try:
            sid = resp.json().get("sid")
        except ValueError as exc:
            raise TwilioUncertain("twilio_create_call_unknown: unreadable body") from exc
        if not sid or not _CALL_SID.fullmatch(str(sid)):
            raise TwilioUncertain("twilio_create_call_unknown: no call sid")
        return str(sid)

    def hangup(self, call_sid: str) -> bool:
        if not _CALL_SID.fullmatch(call_sid):
            raise ValueError("invalid_twilio_call_sid")
        with self._client() as client:
            resp = client.post(f"/Calls/{call_sid}.json", data={"Status": "completed"})
        if resp.status_code == 404:
            return True
        return resp.status_code in (200, 201)

    def get_call(self, call_sid: str) -> dict[str, str | None]:
        if not _CALL_SID.fullmatch(call_sid):
            raise ValueError("invalid_twilio_call_sid")
        with self._client() as client:
            resp = client.get(f"/Calls/{call_sid}.json")
        if resp.status_code != 200:
            raise TwilioError(f"twilio_get_call_failed: HTTP {resp.status_code}")
        body = resp.json()
        return {
            "CallSid": str(body.get("sid") or call_sid),
            "CallStatus": str(body.get("status") or ""),
            "CallDuration": str(body["duration"]) if body.get("duration") is not None else None,
            "Price": str(body["price"]) if body.get("price") is not None else None,
            "PriceUnit": str(body["price_unit"]) if body.get("price_unit") is not None else None,
        }
