from enum import StrEnum


class Refusal(StrEnum):
    wallet_disabled = "wallet_disabled"
    wallet_frozen = "wallet_frozen"
    wallet_halted = "wallet_halted"
    wallet_not_configured = "wallet_not_configured"
    no_active_mandate = "no_active_mandate"
    mandate_exhausted = "mandate_exhausted"
    allowance_missing = "allowance_missing"
    allowance_daily_exhausted = "allowance_daily_exhausted"
    allowance_monthly_exhausted = "allowance_monthly_exhausted"
    user_frozen = "user_frozen"
    merchant_blocked = "merchant_blocked"
    merchant_budget_exhausted = "merchant_budget_exhausted"
    over_purchase_cap = "over_purchase_cap"
    over_instance_ceiling = "over_instance_ceiling"
    over_max_amount = "over_max_amount"
    unsupported_terms = "unsupported_terms"
    payee_mismatch = "payee_mismatch"
    purchase_in_flight = "purchase_in_flight"
    purchase_released = "purchase_released"
    duplicate_intent = "duplicate_intent"
    intent_rejected = "intent_rejected"
    intent_check_unavailable = "intent_check_unavailable"
    request_too_large = "request_too_large"
    idempotency_conflict = "idempotency_conflict"
    discovery_unavailable = "discovery_unavailable"
    chain_unavailable = "chain_unavailable"


class WalletRefused(Exception):
    def __init__(self, code: Refusal, detail: str = ""):
        super().__init__(f"{code.value}: {detail}" if detail else code.value)
        self.code = code
        self.detail = detail
