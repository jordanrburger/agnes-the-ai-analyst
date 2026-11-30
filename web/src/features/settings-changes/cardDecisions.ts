import type { SettingRow } from './api'

export type CardDecision = {
  id: string
  action: 'confirm' | 'decline'
  agentId: string
  agentName: string
  summary: string
  deletesAgent: boolean
}

const SHORT_VALUE = 80

export const changeSummary = (rows: readonly SettingRow[]): string =>
  rows
    .map((row) =>
      typeof row.after === 'string' && row.after.length <= SHORT_VALUE
        ? `${row.label}: ${row.after}`
        : row.label,
    )
    .join('; ')

export const addDecision = (
  decisions: readonly CardDecision[],
  decision: CardDecision,
): CardDecision[] => [...decisions.filter((item) => item.id !== decision.id), decision]

const VERB: Record<CardDecision['action'], string> = { confirm: 'applied', decline: 'declined' }

const described = (item: CardDecision) =>
  `the settings change for ${item.agentName}${item.summary ? ` (${item.summary})` : ''}`

export const decisionMessage = (
  decisions: readonly CardDecision[],
  chatAgentId: string | null | undefined,
): string | null => {
  const told = decisions.filter((item) => !(item.deletesAgent && item.agentId === chatAgentId))
  const [only, ...rest] = told
  if (!only) return null
  if (rest.length === 0) return `I ${VERB[only.action]} ${described(only)} on its card.`
  return [
    'I decided these settings cards:',
    ...told.map((item) => `- ${VERB[item.action]} ${described(item)}`),
  ].join('\n')
}
