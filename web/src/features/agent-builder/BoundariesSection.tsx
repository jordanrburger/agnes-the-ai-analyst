import { useEffect, useState } from 'react'
import { FactList, Note } from '../../patterns'
import { BuilderSection } from '../../patterns/BuilderShell'
import {
  boundariesSummary,
  boundaryRows,
  dailyCap,
  dailyNote,
  msUntilNextUtcMidnight,
  scopeItems,
  type AgentFacts,
  type DailyLimit,
} from '../agent-settings/autonomyModel'
import { useSectionLink } from '../agent-settings/sectionLink'

const NO_FACTS: AgentFacts = {
  model: '',
  tokenBudgetMonthly: null,
  runtime: 'sandbox',
  runReview: 'off',
  ownerUserId: '',
  scoped: false,
  policiedTables: [],
  collections: [],
}

export const DAILY_LIMIT_EVENT = 'agnes:daily-limit-reached'

export function useDailyLimit(initial: DailyLimit | null | undefined) {
  const [limits, setLimits] = useState<DailyLimit | null>(initial ?? null)
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => setLimits(initial ?? null), [initial])
  const capped = dailyCap(limits) > 0
  useEffect(() => {
    if (!capped) return
    const reached = () => {
      setLimits((was) =>
        was ? { ...was, limit_reached: true, as_of: new Date().toISOString() } : was,
      )
      setNow(Date.now())
    }
    const visible = () => {
      if (document.visibilityState === 'visible') setNow(Date.now())
    }
    let timer = 0
    const schedule = () => {
      timer = window.setTimeout(() => {
        setNow(Date.now())
        schedule()
      }, msUntilNextUtcMidnight(Date.now()))
    }
    schedule()
    window.addEventListener(DAILY_LIMIT_EVENT, reached)
    document.addEventListener('visibilitychange', visible)
    return () => {
      window.clearTimeout(timer)
      window.removeEventListener(DAILY_LIMIT_EVENT, reached)
      document.removeEventListener('visibilitychange', visible)
    }
  }, [capped])
  return { limits, now }
}

export function BoundariesSection({
  number,
  facts,
  limits: initial,
}: {
  number: number
  facts: AgentFacts | undefined
  limits: DailyLimit | null | undefined
}) {
  const link = useSectionLink('boundaries')
  const { limits, now } = useDailyLimit(initial)
  const shown = facts ?? NO_FACTS
  const daily = dailyNote(limits, now)
  const scope = scopeItems(shown)
  return (
    <BuilderSection
      {...link}
      number={number}
      title="Boundaries"
      note="limits it runs within"
      summary={boundariesSummary(shown, limits, now)}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Your admin sets one daily AI spend limit per person; the model and the monthly token cap are
        this agent’s own settings.
      </p>
      <FactList facts={boundaryRows(shown, limits, now)} label="Boundaries" />
      {daily && <Note tone="neutral">{daily}</Note>}
      <Note tone="neutral">
        This agent reaches only what you attached under Data &amp; resources, within{' '}
        <strong>your</strong> permissions, and it loses that the moment you do. When a teammate runs
        it, a Slack mention included, it also stays within their own access.
      </Note>
      {scope.length > 0 && (
        <Note tone="warn">
          A schedule, “run now” or an inbound trigger runs this agent with <strong>your</strong>{' '}
          access. For this data that means:
          <ul className="tw:m-0 tw:pl-5">
            {scope.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </Note>
      )}
    </BuilderSection>
  )
}
