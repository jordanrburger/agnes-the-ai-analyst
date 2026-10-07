import type { AllowanceState } from '../api/allowances'
import { money, personLabel, utcText, type ControlState } from '../ui'

export function allowanceControlState(state: AllowanceState | null): ControlState {
  if (!state) return { allowance: 'None' }
  return {
    daily_limit: money(state.daily_usd),
    monthly_limit: money(state.monthly_usd),
    frozen: state.frozen ? 'Yes' : 'No',
    reason: state.frozen_reason,
    frozen_by: state.frozen_by ? personLabel(state.frozen_by) : null,
    frozen_at: state.frozen_at ? utcText(state.frozen_at) : null,
  }
}
