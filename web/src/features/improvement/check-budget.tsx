import { dayAndClock, Note } from '../../patterns'
import { settingAnchor } from '../../patterns/settingsParts'
import { autopilotOn } from './autopilot'
import { money } from './loop-columns'
import type { Pipeline } from './types'
import { pluralize } from '../../patterns/pluralize'

export const CHECK_BUDGET_SETTING = `/admin/server-config/knowledge#${settingAnchor(
  'corporate_memory_v2.check_daily_budget_usd',
)}`

const HEADINGS = {
  near: "Today's memory check budget is nearly spent",
  spent: "Today's memory check budget is spent",
  over: 'Memory checks went over the daily budget',
  too_small: 'The memory check budget is smaller than one check',
} as const

function waitingText(waiting: number): string {
  if (!waiting) return ''
  const who = pluralize(waiting, 'proposal waits', 'proposals wait')
  return ` ${who} for checks; they run in order, oldest first.`
}

export function CheckBudgetNote({ pipeline }: { pipeline: Pipeline }) {
  if (autopilotOn()) return null
  const state = pipeline.check_budget_state
  if (state !== 'near' && state !== 'spent' && state !== 'over' && state !== 'too_small')
    return null
  const spend = `${money(pipeline.check_spent_today_usd)} of ${money(pipeline.check_budget_usd)}`
  const resets = dayAndClock(pipeline.check_budget_resets_at)
  const tooSmall = `One check costs about ${money(pipeline.check_estimate_usd)}, more than the ${money(pipeline.check_budget_usd)} daily budget, so no check can run until it is raised.`
  const body =
    state === 'too_small'
      ? `${tooSmall}${waitingText(pipeline.checks_waiting)}`
      : state === 'near'
        ? `Checks spent ${spend} today. Checks stop when the budget is reached and start again after it resets (${resets}).`
        : pipeline.check_budget_too_small
          ? `Checks spent ${spend} today. ${tooSmall}${waitingText(pipeline.checks_waiting)}`
          : `Checks spent ${spend} today. No check starts until the budget resets (${resets}).${waitingText(pipeline.checks_waiting)}`
  return (
    <Note
      tone={state === 'over' || state === 'too_small' ? 'danger' : 'warn'}
      heading={HEADINGS[state]}
      actions={[{ label: 'Change the budget', href: CHECK_BUDGET_SETTING }]}
    >
      {body}
    </Note>
  )
}
