import { pluralize } from '../../patterns/pluralize'

export type CardDecision = {
  id: string
  action: 'confirm' | 'decline'
  agentId: string
  deletesAgent: boolean
}

export const addDecision = (
  decisions: readonly CardDecision[],
  decision: CardDecision,
): CardDecision[] => [...decisions.filter((item) => item.id !== decision.id), decision]

const VERB: Record<CardDecision['action'], string> = { confirm: 'applied', decline: 'declined' }

export const decisionMessage = (
  decisions: readonly CardDecision[],
  chatAgentId: string | null | undefined,
): string | null => {
  const told = decisions.filter((item) => !(item.deletesAgent && item.agentId === chatAgentId))
  const [only, ...rest] = told
  if (!only) return null
  if (rest.length === 0) return `I ${VERB[only.action]} the change on its card.`
  const parts = (['confirm', 'decline'] as const).flatMap((action) => {
    const count = told.filter((item) => item.action === action).length
    return count === 0 ? [] : [`${VERB[action]} ${pluralize(count, 'change')}`]
  })
  return `I ${parts.join(' and ')} on their cards.`
}
