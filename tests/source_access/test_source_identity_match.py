from __future__ import annotations

import pytest

from app.api.source_credentials import identity_matches


def _claims(email: str, *, verified: bool = True) -> dict:
    return {"email": email, "email_verified": verified, "sub": "s"}


@pytest.mark.parametrize(
    ("google", "agnes"),
    [
        ("Alice@Example.com", "alice@example.com"),
        ("alice@EXAMPLE.COM", "alice@example.com"),
        (" alice@example.com ", "alice@example.com"),
        ("alice@bücher.example", "alice@xn--bcher-kva.example"),
        ("alice@xn--bcher-kva.example", "alice@bücher.example"),
        ("jürgen@example.com", "jürgen@example.com"),
    ],
)
def test_the_same_address_matches(google, agnes):
    assert identity_matches(_claims(google), agnes)


@pytest.mark.parametrize(
    ("google", "agnes"),
    [
        ("Kelvin@example.com", "kelvin@example.com"),
        ("kelvin@example.com", "Kelvin@example.com"),
        ("ıan@example.com", "ian@example.com"),
        ("ian@example.com", "İan@example.com"),
        ("JÜRGEN@example.com", "jürgen@example.com"),
        ("straße@example.com", "strasse@example.com"),
        ("alice@example.com", "alice@example.co"),
        ("alice@examplK.com", "alice@examplk.com"),
        ("alice@example.com", "bob@example.com"),
    ],
)
def test_lookalike_spellings_do_not_match(google, agnes):
    assert not identity_matches(_claims(google), agnes)


def test_an_unverified_google_email_never_matches():
    assert not identity_matches(_claims("alice@example.com", verified=False), "alice@example.com")


@pytest.mark.parametrize("email", [None, "", "no-at-sign", "@example.com", "alice@"])
def test_a_malformed_address_never_matches(email):
    assert not identity_matches({"email": email, "email_verified": True}, "alice@example.com")
    assert not identity_matches(_claims("alice@example.com"), email or "")
