import { Badge } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  IndexBody,
  KpiTiles,
  Note,
  StateView,
  type Column,
  type DetailSection,
  type KpiTile,
} from '../../patterns'
import {
  dashboardApi,
  type DashboardOverview,
  type DashboardSignal,
  type SetupChain,
  type SetupStep,
} from './api'

function signalTile(signal: DashboardSignal, verb: string): KpiTile {
  if (signal.failed) {
    return {
      label: signal.title,
      value: '—',
      footnote: 'Could not be checked — see the server log.',
    }
  }
  return {
    label: signal.title,
    value: signal.href ? (
      <AppLink href={signal.href} aria-label={`${verb}: ${signal.title} (${signal.count})`}>
        {signal.count}
      </AppLink>
    ) : (
      signal.count
    ),
    footnote: signal.blurb,
  }
}

function SignalTiles({
  label,
  signals,
  verb,
  empty,
}: {
  label: string
  signals: DashboardSignal[]
  verb: string
  empty: string
}) {
  if (signals.length === 0) return <StateView state="empty" message={empty} />
  return (
    <KpiTiles
      label={label}
      tiles={signals.map((signal) => signalTile(signal, verb))}
      columns={signals.length >= 4 ? 4 : signals.length === 3 ? 3 : 2}
    />
  )
}

function NeedsFixing({ api }: { api: ApiClient }) {
  const query = useQuery({
    queryKey: ['admin-dashboard', 'signals'],
    queryFn: () => dashboardApi(api).signals(),
  })
  if (query.isPending) return <StateView state="loading" message="Checking instance health…" />
  if (query.isError)
    return <StateView state="failed" message="Instance health could not be checked." />
  return (
    <SignalTiles
      label="Needs fixing"
      signals={query.data}
      verb="Fix"
      empty="Everything is running normally."
    />
  )
}

function stepMark(step: SetupStep) {
  if (step.failed)
    return (
      <Badge variant="pill" color="amber-inverse">
        Not checked
      </Badge>
    )
  if (step.done)
    return (
      <Badge variant="pill" color="green-inverse">
        ✓ Done
      </Badge>
    )
  if (step.current)
    return (
      <Badge variant="pill" color="blue-inverse">
        Do this next
      </Badge>
    )
  return (
    <Badge variant="pill" color="gray-inverse">
      Step {step.n}
    </Badge>
  )
}

const STEP_COLUMNS: Column<SetupStep>[] = [
  { id: 'state', header: 'State', cell: stepMark },
  { id: 'step', header: 'Step', cell: (step) => step.title },
  { id: 'detail', header: 'Where it stands', cell: (step) => step.detail },
  {
    id: 'go',
    header: 'Open',
    cell: (step) =>
      step.failed ? null : (
        <AppLink href={step.done ? step.done_href : step.href}>
          {step.done ? step.done_cta : step.cta} →
        </AppLink>
      ),
  },
]

function SetupBody({ setup }: { setup: SetupChain }) {
  const current = setup.steps.find((step) => step.current && !step.failed)
  const gaps = setup.steps.filter(
    (step) => step.health?.level === 'warn' && step.health.href && !step.failed,
  )
  return (
    <>
      {current && (
        <Note
          tone="neutral"
          heading={`Next: ${current.title}`}
          action={{ label: `${current.cta} →`, href: current.href }}
        >
          {current.why}
          {current.aside && (
            <>
              {' '}
              <AppLink href={current.aside.href}>{current.aside.label} →</AppLink>
            </>
          )}
        </Note>
      )}
      {gaps.map((step) => (
        <Note
          key={step.key}
          tone="warn"
          action={{ label: 'Open →', href: step.health?.href ?? step.href }}
        >
          {step.health?.text}
        </Note>
      ))}
      <IndexBody<SetupStep>
        columns={STEP_COLUMNS}
        rows={setup.steps}
        rowKey={(step) => step.key}
        state="ready"
        messages={{ loading: 'Loading setup…', empty: 'No setup steps.' }}
      />
    </>
  )
}

export function overviewSections(overview: DashboardOverview, api: ApiClient): DetailSection[] {
  const sections: DetailSection[] = []
  const setup = overview.setup
  if (setup) {
    sections.push({
      id: 'admin-setup',
      title: setup.complete ? 'Setup complete' : 'Set up this instance',
      meta: `${setup.done_count} of ${setup.total} done`,
      collapsible: setup.complete ? 'closed' : 'open',
      body: <SetupBody setup={setup} />,
    })
  } else {
    sections.push({
      id: 'admin-setup',
      title: 'Set up this instance',
      body: (
        <Note tone="warn" heading="Setup could not be checked">
          See the server log.
        </Note>
      ),
    })
  }
  sections.push(
    {
      id: 'needs-you',
      title: 'Needs you',
      meta: 'Decisions waiting on an admin',
      body: (
        <SignalTiles
          label="Needs you"
          signals={overview.needs_you}
          verb="Review"
          empty="Nothing needs your attention."
        />
      ),
    },
    {
      id: 'needs-fixing',
      title: 'Needs fixing',
      meta: 'Sync, marketplaces, tool errors and memory checks',
      body: <NeedsFixing api={api} />,
    },
  )
  return sections
}
