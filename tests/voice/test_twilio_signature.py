from src.voice.twilio import validate_signature

URL = "https://mycompany.com/myapp.php?foo=1&bar=2"
PARAMS = {
    "CallSid": "CA1234567890ABCDE",
    "Caller": "+12349013030",
    "Digits": "1234",
    "From": "+12349013030",
    "To": "+18005551212",
}
SIGNATURE = "0/KCTR6DLpKmkAf8muzZqo1nDgQ="


def test_signature_matches_twilio_reference_vector():
    assert validate_signature(URL, PARAMS, SIGNATURE, "12345")


def test_signature_rejects_tampered_params():
    assert not validate_signature(URL, {**PARAMS, "Digits": "1235"}, SIGNATURE, "12345")


def test_signature_rejects_wrong_token_and_empty_signature():
    assert not validate_signature(URL, PARAMS, SIGNATURE, "54321")
    assert not validate_signature(URL, PARAMS, "", "12345")
