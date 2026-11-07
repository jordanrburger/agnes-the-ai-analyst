import { UsageBar } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { CompactPanelApi } from './api'
import { budgetFigures } from './model'
import { PanelCard } from './PanelCard'

export function BudgetCard({ api, agentId }: { api: CompactPanelApi; agentId: string }) {
  const budgets = useQuery({
    queryKey: ['agent-panel-budgets', agentId],
    queryFn: () => api.budgets(agentId),
    retry: false,
  })
  const shown = budgets.data ?? []
  if (shown.length === 0) return null
  return (
    <PanelCard card="budget" title="Spending">
      <ul className="agent-panel-compact__list">
        {shown.map((budget) => {
          const figures = budgetFigures(budget)
          return (
            <li key={budget.id} title={budget.task}>
              <UsageBar value={figures.spentShare} label={figures.label} />
            </li>
          )
        })}
      </ul>
    </PanelCard>
  )
}
