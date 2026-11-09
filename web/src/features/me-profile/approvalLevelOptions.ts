import type { ApprovalLevel } from './api'

export const APPROVAL_LEVEL_OPTIONS: { value: ApprovalLevel; label: string }[] = [
  { value: 'ask', label: 'Always ask' },
  { value: 'except_critical', label: 'Everything except critical: what I ask for in a chat' },
  { value: 'everything', label: 'Everything: also on their own and in scheduled runs' },
]

export const APPROVAL_LEVEL_HELP =
  'Deleting an agent, sharing with everyone and plans always ask; spending over a wallet budget is refused by the wallet. You can choose differently for one agent in its Unattended approvals section.'

const LEVELS: readonly string[] = APPROVAL_LEVEL_OPTIONS.map((option) => option.value)

const isApprovalLevel = (value: string): value is ApprovalLevel => LEVELS.includes(value)

export const approvalLevelOf = (value: unknown): ApprovalLevel =>
  typeof value === 'string' && isApprovalLevel(value) ? value : 'ask'
