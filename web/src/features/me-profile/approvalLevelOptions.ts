import type { ApprovalLevel } from './api'

export const APPROVAL_LEVEL_OPTIONS: { value: ApprovalLevel; label: string }[] = [
  { value: 'ask', label: 'Never: always ask me first' },
  { value: 'except_critical', label: 'What I ask for in a chat, except critical actions' },
  { value: 'everything', label: 'Everything, also on their own and in scheduled runs' },
]

export const APPROVAL_LEVEL_HELP =
  'Deleting an agent, sharing with everyone and spending over a wallet budget always ask. You can choose differently for one agent in its Unattended approvals section.'

const LEVELS: readonly string[] = APPROVAL_LEVEL_OPTIONS.map((option) => option.value)

const isApprovalLevel = (value: string): value is ApprovalLevel => LEVELS.includes(value)

export const approvalLevelOf = (value: unknown): ApprovalLevel =>
  typeof value === 'string' && isApprovalLevel(value) ? value : 'ask'
