import type { ApprovalLevel } from './api'

const LEVEL_NAMES: Record<ApprovalLevel, string> = {
  ask: 'Always ask',
  except_critical: 'Everything except critical',
  everything: 'Everything',
}

export const APPROVAL_LEVEL_OPTIONS: { value: ApprovalLevel; label: string }[] = [
  { value: 'ask', label: LEVEL_NAMES.ask },
  { value: 'except_critical', label: `${LEVEL_NAMES.except_critical}: what I ask for in a chat` },
  {
    value: 'everything',
    label: `${LEVEL_NAMES.everything}: also on their own and in scheduled runs`,
  },
]

export const APPROVAL_LEVEL_HELP =
  'Deleting an agent, sharing with everyone and plans always ask; spending over a wallet budget is refused by the wallet. You can choose differently for one agent in its Unattended approvals section.'

const LEVELS: readonly string[] = APPROVAL_LEVEL_OPTIONS.map((option) => option.value)

const isApprovalLevel = (value: string): value is ApprovalLevel => LEVELS.includes(value)

export const approvalLevelOf = (value: unknown): ApprovalLevel =>
  typeof value === 'string' && isApprovalLevel(value) ? value : 'ask'

const rank = (level: ApprovalLevel): number => LEVELS.indexOf(level)

export const approvalLevelOptionsWithin = (limit: ApprovalLevel | null | undefined) =>
  limit
    ? APPROVAL_LEVEL_OPTIONS.filter((option) => rank(option.value) <= rank(limit))
    : APPROVAL_LEVEL_OPTIONS

export const isWithinLimit = (
  level: ApprovalLevel | null | undefined,
  limit: ApprovalLevel | null | undefined,
): boolean => !level || !limit || rank(level) <= rank(limit)

export const heldToLimit = (
  level: ApprovalLevel,
  limit: ApprovalLevel | null | undefined,
): ApprovalLevel => (limit && rank(level) > rank(limit) ? limit : level)

export const withLimitNote = (text: string, limit: ApprovalLevel | null | undefined): string =>
  limit && limit !== 'everything'
    ? `${text} Your admin allows at most ${LEVEL_NAMES[limit]} on this instance.`
    : text
