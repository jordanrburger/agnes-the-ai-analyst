import { dayAndClock, Note } from '../../patterns'
import { settingAnchor } from '../../patterns/settingsParts'
import { money } from './loop-columns'
import type { Pipeline } from './types'

export const CHECK_BUDGET_SETTING = `/admin/server-config/knowledge#${settingAnchor(
  'corporate_memory_v2.check_daily_budget_usd',
)}`

const HEADINGS = {
  near: "Today's memory check budget is nearly spent",
  spent: "Today's memory check budget is spent",
  over: 'Memory checks went over the daily budget',
} as const

function waitingText(waiting: number): string {
  if (!waiting) return ''
  const who = waiting === 1 ? '1 proposal waits' : `${waiting} proposals wait`
  return ` ${who} for checks; they run in order, oldest first.`
}

export function CheckBudgetNote({ pipeline }: { pipeline: Pipeline }) {
  const state = pipeline.check_budget_state
  if (state !== 'near' && state !== 'spent' && state !== 'over') return null
  const spend = `${money(pipeline.check_spent_today_usd)} of ${money(pipeline.check_budget_usd)}`
  const resets = dayAndClock(pipeline.check_budget_resets_at)
  const body =
    state === 'near'
      ? `Checks spent ${spend} today. Checks stop when the budget is reached and start again after it resets (${resets}).`
      : `Checks spent ${spend} today. No check starts until the budget resets (${resets}).${waitingText(pipeline.checks_waiting)}`
  return (
    <Note
      tone={state === 'over' ? 'danger' : 'warn'}
      heading={HEADINGS[state]}
      actions={[{ label: 'Change the budget', href: CHECK_BUDGET_SETTING }]}
    >
      {body}
    </Note>
  )
}
