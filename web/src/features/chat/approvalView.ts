import type { JsonValue } from '../../api/chatFrames'
import {
  approvalButtons,
  describePreview,
  plainToolName,
  type ApprovalPreview,
} from './approvalPreview'
import type { ApprovalCard, ApprovalDecision } from './model'
import { maskSecrets, maskSecretText } from './secretMask'
import { toolLabel } from './stepLabels'

export interface ApprovalFact {
  label: string
  value: string
}

export interface ApprovalView {
  question: string
  allowLabel: string
  denyLabel: string
  danger: boolean
  warnings: string[]
  refusal?: string
  plan: string
  preview: ApprovalPreview | null
  facts: ApprovalFact[]
  code: string
  details: string
}

export const APPROVAL_RECORD: Readonly<Record<ApprovalDecision, string>> = {
  allow: 'You allowed',
  allow_session: 'You allowed for this chat',
  deny: 'You declined',
  timeout: 'Expired',
  cancelled: 'Not answered',
  unattended: 'Nobody could answer',
}

export const STEP_APPROVAL: Readonly<Record<ApprovalDecision | 'waiting', string>> = {
  waiting: 'waiting for your OK',
  allow: 'approved by you',
  allow_session: 'approved by you for this chat',
  deny: 'denied by you',
  timeout: 'approval timed out',
  unattended: 'denied — nobody could answer',
  cancelled: 'not answered',
}

export const REFUSED_STEP: Readonly<Partial<Record<ApprovalDecision | 'waiting', string>>> = {
  timeout: 'Waited for your OK; not done',
  deny: 'You said no; not done',
  unattended: 'Needed an OK nobody could give here; not done',
}

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const parsedCommand = (command: string): JsonValue | undefined => {
  const trimmed = command.trim()
  if (!trimmed.startsWith('{')) return undefined
  try {
    const value: JsonValue = JSON.parse(trimmed)
    return value
  } catch {
    return undefined
  }
}

const WRAPPED_COMMAND = /^[\w.-]+\(([\s\S]*)\)$/

const commandArgs = (command: string): Record<string, JsonValue> | undefined => {
  const wrapped = WRAPPED_COMMAND.exec(command.trim())
  const value = parsedCommand(wrapped?.[1] ?? command)
  return isRecord(value) ? value : undefined
}

const labelOf = (key: string) => {
  const words = key.replace(/[_-]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

const argFacts = (command: string): ApprovalFact[] => {
  const value = parsedCommand(command)
  if (!isRecord(value)) return []
  const masked = maskSecrets(value)
  if (!isRecord(masked)) return []
  return Object.entries(masked).map(([key, v]) => ({
    label: labelOf(key),
    value: v === null || v === '' ? '(empty)' : typeof v === 'string' ? v : JSON.stringify(v),
  }))
}

const commandText = (command: string) => {
  const trimmed = command.trim()
  if (!trimmed || trimmed === '{}') return ''
  const value = parsedCommand(trimmed)
  return value === undefined ? maskSecretText(trimmed) : JSON.stringify(maskSecrets(value), null, 2)
}

const questionFor = (card: ApprovalCard, brand: string, preview: ApprovalPreview | null) => {
  if (card.plan) return 'Start working from this plan?'
  if (preview) return preview.question
  if (plainToolName(card.tool) === 'Bash') return 'Run this command?'
  const label = card.tool ? toolLabel(card.tool, {}) : ''
  return label ? `Allow ${brand} to use “${label}”?` : `Allow ${brand} to continue?`
}

export const approvalView = (card: ApprovalCard, brand: string): ApprovalView => {
  const args = commandArgs(card.command)
  const preview = card.plan ? null : describePreview(card.preview, brand, args)
  const buttons = preview
    ? { allowLabel: preview.allowLabel, denyLabel: preview.denyLabel, danger: preview.danger }
    : approvalButtons(card.plan ? 'plan' : plainToolName(card.tool), undefined, args)
  const facts = card.plan || preview ? [] : argFacts(card.command)
  const code = card.plan || preview || facts.length > 0 ? '' : commandText(card.command)
  return {
    question: questionFor(card, brand, preview),
    ...buttons,
    warnings: preview?.warnings ?? [],
    refusal: preview?.refusal,
    plan: card.plan,
    preview,
    facts,
    code,
    details: preview ? commandText(card.command) : '',
  }
}
