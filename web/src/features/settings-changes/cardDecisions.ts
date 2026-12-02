import type { SettingRow } from './api'

export type CardDecision = {
  id: string
  action: 'confirm' | 'decline'
  agentId: string
  agentName: string
  summary: string
  deletesAgent: boolean
}

export const changeSummary = (rows: readonly SettingRow[]): string =>
  [...new Set(rows.map((row) => row.label))].join(', ')

export const addDecision = (
  decisions: readonly CardDecision[],
  decision: CardDecision,
): CardDecision[] => [...decisions.filter((item) => item.id !== decision.id), decision]

const SHORT = 'I decided the settings cards above.'
const MANY_LEAD = 'I decided these settings cards:'

const VERB: Record<CardDecision['action'], string> = { confirm: 'applied', decline: 'declined' }

const described = (item: CardDecision) =>
  `the settings change for ${item.agentName}${item.summary ? ` (${item.summary})` : ''}`

export const decisionMessage = (
  decisions: readonly CardDecision[],
  chatAgentId: string | null | undefined,
  maxChars?: number,
): string | null => {
  const told = decisions.filter((item) => !(item.deletesAgent && item.agentId === chatAgentId))
  const [only, ...rest] = told
  if (!only) return null
  const text =
    rest.length === 0
      ? `I ${VERB[only.action]} ${described(only)} on its card.`
      : [MANY_LEAD, ...told.map((item) => `- ${VERB[item.action]} ${described(item)}`)].join('\n')
  return (
    [text, SHORT].find(
      (candidate) => maxChars === undefined || [...candidate].length <= maxChars,
    ) ?? null
  )
}

const ONE = /^I (applied|declined) the settings change for [\s\S]+ on its card\.$/
const LINE = /^- (applied|declined) the settings change for .+$/

export const isDecisionMessage = (text: string): boolean => {
  if (text === SHORT || ONE.test(text)) return true
  const [lead, ...lines] = text.split('\n')
  return lead === MANY_LEAD && lines.length > 1 && lines.every((line) => LINE.test(line))
}
