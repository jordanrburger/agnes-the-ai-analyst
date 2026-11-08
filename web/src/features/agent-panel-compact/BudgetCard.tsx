import { UsageBar } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import type { CompactPanelApi } from './api'
import { CardFailed } from './CardFailed'
import { budgetFigures, budgetLabel, REFRESH_MS, spendableBudgets } from './model'
import { PanelCard } from './PanelCard'

const walletAbsent = (error: unknown) =>
  error instanceof ApiError && [403, 404, 501].includes(error.status)

export function BudgetCard({ api, agentId }: { api: CompactPanelApi; agentId: string }) {
  const budgets = useQuery({
    queryKey: ['agent-panel-budgets', agentId],
    queryFn: () => api.budgets(agentId),
    select: (rows) => spendableBudgets(rows, Date.now()),
    refetchInterval: REFRESH_MS,
    retry: false,
  })
  const shown = budgets.data ?? []
  if (budgets.isError && !walletAbsent(budgets.error))
    return (
      <PanelCard card="budget" title="Spending">
        <CardFailed
          message="Spending could not be loaded."
          onRetry={() => void budgets.refetch()}
        />
      </PanelCard>
    )
  if (shown.length === 0) return null
  return (
    <PanelCard card="budget" title="Spending">
      <ul className="agent-panel-compact__list">
        {shown.map((budget) => {
          const figures = budgetFigures(budget)
          return (
            <li key={budget.id} title={budget.task}>
              <UsageBar value={figures.spentShare} label={budgetLabel(figures)} />
            </li>
          )
        })}
      </ul>
    </PanelCard>
  )
}
