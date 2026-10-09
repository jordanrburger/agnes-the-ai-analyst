from __future__ import annotations

import base64
import hashlib
import hmac
import re
from collections.abc import Mapping
from xml.sax.saxutils import escape, quoteattr

import httpx

TWILIO_API_BASE = "https://api.twilio.com/2010-04-01/Accounts"
TWILIO_TIMEOUT_S = 10.0
_CALL_SID = re.compile(r"CA[0-9a-fA-F]{32}")


class TwilioError(Exception):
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


def _say(text: str, language: str) -> str:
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

    def create_call(self, *, to: str, from_: str, twiml: str) -> str:
        with self._client() as client:
            resp = client.post("/Calls.json", data={"To": to, "From": from_, "Twiml": twiml})
        if resp.status_code not in (200, 201):
            raise TwilioError(f"twilio_create_call_failed: HTTP {resp.status_code}")
        sid = resp.json().get("sid")
        if not sid:
            raise TwilioError("twilio_create_call_failed: no call sid")
        return str(sid)

    def hangup(self, call_sid: str) -> bool:
        if not _CALL_SID.fullmatch(call_sid):
            raise ValueError("invalid_twilio_call_sid")
        with self._client() as client:
            resp = client.post(f"/Calls/{call_sid}.json", data={"Status": "completed"})
        if resp.status_code == 404:
            return True
        return resp.status_code in (200, 201)
