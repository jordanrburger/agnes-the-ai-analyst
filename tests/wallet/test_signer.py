import pytest
from eth_account import Account
from eth_account.messages import encode_typed_data

from src.wallet import signer as signer_mod
from src.wallet.networks import BASE_SEPOLIA
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.signer import SignerMismatch, operating_signer
from src.wallet.x402 import TransferAuthorization, typed_data

PAYEE = "0x209693Bc6afc0C5328bA36FaF03C514EF312287C"


class FakeVault:
    def __init__(self, value):
        self.value = value

    def get(self, key):
        assert key == "wallet/operating_key"
        return self.value


@pytest.fixture
def account():
    return Account.create()


@pytest.fixture
def configured(monkeypatch, account):
    monkeypatch.setattr(signer_mod, "system_secrets_repo", lambda: FakeVault(account.key.hex()))
    monkeypatch.setattr(signer_mod, "get_value", lambda *a, **k: "5")
    return account


def auth(from_addr, value=250000):
    return TransferAuthorization(
        from_addr=from_addr,
        to=PAYEE,
        value=value,
        valid_after=0,
        valid_before=2000000000,
        nonce="0x" + "ab" * 32,
    )


def test_signature_recovers_to_operating_address(configured):
    signer = operating_signer()
    assert signer.address == configured.address
    a = auth(configured.address)
    sig = signer.sign_authorization(a, "USDC", "2", BASE_SEPOLIA)
    assert sig.startswith("0x")
    message = encode_typed_data(full_message=typed_data(a, "USDC", "2", BASE_SEPOLIA))
    assert Account.recover_message(message, signature=sig) == configured.address


def test_signer_refuses_foreign_from_address(configured):
    other = Account.create()
    with pytest.raises(SignerMismatch):
        operating_signer().sign_authorization(auth(other.address), "USDC", "2", BASE_SEPOLIA)


def test_signer_from_address_is_case_insensitive(configured):
    sig = operating_signer().sign_authorization(auth(configured.address.lower()), "USDC", "2", BASE_SEPOLIA)
    assert sig.startswith("0x")


def test_signer_refuses_over_ceiling(configured):
    with pytest.raises(WalletRefused) as exc:
        operating_signer().sign_authorization(auth(configured.address, 5_000_001), "USDC", "2", BASE_SEPOLIA)
    assert exc.value.code == Refusal.over_instance_ceiling


def test_signer_allows_exactly_ceiling(configured):
    a = auth(configured.address, 5_000_000)
    sig = operating_signer().sign_authorization(a, "USDC", "2", BASE_SEPOLIA)
    message = encode_typed_data(full_message=typed_data(a, "USDC", "2", BASE_SEPOLIA))
    assert Account.recover_message(message, signature=sig) == configured.address


def test_signer_missing_key_is_not_configured(monkeypatch):
    monkeypatch.setattr(signer_mod, "system_secrets_repo", lambda: FakeVault(None))
    with pytest.raises(WalletRefused) as exc:
        operating_signer()
    assert exc.value.code == Refusal.wallet_not_configured


def test_signer_reads_vault_key_on_every_call(monkeypatch):
    first, second = Account.create(), Account.create()
    vault = FakeVault(first.key.hex())
    monkeypatch.setattr(signer_mod, "system_secrets_repo", lambda: vault)
    monkeypatch.setattr(signer_mod, "get_value", lambda *a, **k: "5")
    assert operating_signer().address == first.address
    vault.value = second.key.hex()
    assert operating_signer().address == second.address
