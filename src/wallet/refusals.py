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
    mandate_task_not_actionable = "mandate_task_not_actionable"
    mandate_changed = "mandate_changed"
    request_too_large = "request_too_large"
    idempotency_conflict = "idempotency_conflict"
    discovery_unavailable = "discovery_unavailable"
    chain_unavailable = "chain_unavailable"
    access_adapter_unknown = "access_adapter_unknown"
    access_network_unavailable = "access_network_unavailable"
    access_not_offered = "access_not_offered"
    use_buy_access = "use_buy_access"
    access_provisioning_failed = "access_provisioning_failed"
    renewal_in_flight = "renewal_in_flight"
    access_revoked = "access_revoked"
    access_not_found = "access_not_found"
    not_access_manager = "not_access_manager"
    sharing_beyond_reach = "sharing_beyond_reach"
    sharing_locked = "sharing_locked"
    finance_can_only_narrow = "finance_can_only_narrow"
    invalid_access_amount = "invalid_access_amount"
    caller_unresolved = "caller_unresolved"
    access_operation_lost = "access_operation_lost"
    invalid_sharing = "invalid_sharing"
    nothing_to_reprovision = "nothing_to_reprovision"
    access_tool_not_testable = "access_tool_not_testable"
    run_cancelled = "run_cancelled"
    authorization_ceiling_invalid = "authorization_ceiling_invalid"


class WalletRefused(Exception):
    def __init__(self, code: Refusal, detail: str = ""):
        super().__init__(f"{code.value}: {detail}" if detail else code.value)
        self.code = code
        self.detail = detail


NO_BUDGET_DETAIL = "No budget for your runs. Create your own in Spending or ask the agent owner to share."
