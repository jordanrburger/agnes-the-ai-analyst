from typing import Protocol

from eth_account import Account
from eth_account.messages import encode_typed_data

from app.instance_config import get_value
from src.repositories import system_secrets_repo
from src.wallet.networks import Network
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.units import usd_to_atomic
from src.wallet.x402 import TransferAuthorization, typed_data


class SignerMismatch(Exception):
    pass


class PaymentSigner(Protocol):
    address: str

    def sign_authorization(
        self, auth: TransferAuthorization, token_name: str, token_version: str, network: Network
    ) -> str: ...


class OperatingSigner:
    def __init__(self, private_key: str):
        self._account = Account.from_key(private_key)
        self.address = self._account.address

    def sign_authorization(
        self, auth: TransferAuthorization, token_name: str, token_version: str, network: Network
    ) -> str:
        if auth.from_addr.lower() != self.address.lower():
            raise SignerMismatch("authorization is not from the operating address")
        ceiling = usd_to_atomic(str(get_value("wallet", "max_purchase_usd", default="5")))
        if auth.value > ceiling:
            raise WalletRefused(Refusal.over_instance_ceiling, "value exceeds max_purchase_usd")
        message = encode_typed_data(full_message=typed_data(auth, token_name, token_version, network))
        signature = self._account.sign_message(message).signature.hex()
        return signature if signature.startswith("0x") else "0x" + signature


def operating_signer() -> PaymentSigner:
    key = system_secrets_repo().get("wallet/operating_key")
    if not key:
        raise WalletRefused(Refusal.wallet_not_configured, "operating key is not set")
    return OperatingSigner(key)
