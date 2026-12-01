import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, ButtonInline, MultiCombobox, Switch, Tabs, TabsContent } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { humanError } from '../../api/errorMessages'
import {
  LoadFailed,
  Note,
  PanelFilter,
  QUICK_FILTER_THRESHOLD,
  StateView,
  matchesAllTerms,
  AppLink,
} from '../../patterns'
import { applyFacets, type Facet, type FacetSelection } from '../../patterns/facets'
import { DialogShell } from '../../patterns/DialogShell'
import { multiPicker, type PickerGroup } from '../../patterns/EditableRows'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { SettingRow } from '../../patterns/SettingRow'
import { toast } from '../../patterns/toast'
import { useAgentAccessQuery } from './queries'
import { agentAccessNeedsPostgres, agentViewsSwitchedOff, dataAppDetailApi } from './api'
import { problemText } from './agentAccessProblems'
import { AGENT_ACCESS_QUERY_KEY } from './keys'
import type {
  AgentAccess,
  AgentAccessAction,
  AgentAccessChart,
  AgentAccessMetric,
  AgentAccessProblem,
  AgentAccessView,
} from './types'

const HELP =
  "A person asking an agent: it reads as that person. A schedule or an agent working alone: it reads as the app's owner. It never sees more than the app would show them."
const WRITER = 'The agent that builds the app writes it into agnes-config/views.json.'
const NEEDS_DESCRIPTION = `The app has no description for agents yet. ${WRITER}`
const NEEDS_SYNC = 'The description changed. Sync to use it.'

function syncProblems(error: unknown): AgentAccessProblem[] {
  if (!(error instanceof ApiError)) return []
  const detail = error.detail as { problems?: AgentAccessProblem[] } | undefined
  return Array.isArray(detail?.problems) ? detail.problems : []
}

function thresholdText(metric: AgentAccessMetric): string | null {
  const warning = metric.thresholds?.warning
  const critical = metric.thresholds?.critical
  const parts = [
    warning != null ? `warning at ${formatNumber(warning)}` : null,
    critical != null ? `critical at ${formatNumber(critical)}` : null,
  ].filter((part): part is string => part !== null)
  return parts.length > 0 ? parts.join(', ') : null
}

function Described({ title, lines }: { title: string; lines: (string | null | undefined)[] }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <strong className="tw:text-sm">{title}</strong>
      {lines
        .filter((line): line is string => Boolean(line))
        .map((line) => (
          <span key={line} className="tw:text-sm tw:text-muted-foreground">
            {line}
          </span>
        ))}
    </div>
  )
}

function NoDescription({ what }: { what: string }) {
  return <StateView state="empty" message={`No description yet for ${what}. ${WRITER}`} />
}

function metricLines(metric: AgentAccessMetric): string[] {
  return [
    metric.description ?? '',
    metric.unit ? `Unit: ${metric.unit}` : '',
    thresholdText(metric) ?? '',
  ].filter(Boolean)
}

function chartLines(chart: AgentAccessChart): string[] {
  return [chart.description ?? '', chart.goal ? `Goal: ${chart.goal}` : ''].filter(Boolean)
}

function viewLines(view: AgentAccessView): string[] {
  const parameters = view.parameters.map((p) => {
    const fallback = p.default == null || p.default === '' ? '' : `, default ${String(p.default)}`
    return `${p.name} (${p.required ? 'required' : 'optional'}${fallback})`
  })
  return [
    view.description ?? '',
    parameters.length > 0 ? `Parameters: ${parameters.join('; ')}` : 'No parameters',
    `Returns up to ${pluralize(view.row_limit, 'row')}`,
  ].filter(Boolean)
}

function actionLines(action: AgentAccessAction): string[] {
  const parameters = action.parameters.map(
    (p) => `${p.name} (${p.required ? 'required' : 'optional'})`,
  )
  return [
    action.description ?? '',
    `Method: ${action.method}`,
    parameters.length > 0 ? `Parameters: ${parameters.join('; ')}` : 'No parameters',
  ].filter(Boolean)
}

interface TabEntry {
  key: string
  kind: 'Data' | 'Chart' | 'Metric' | 'Action'
  label: string
  detail: string
  tabId: string
  tabLabel: string
}

const NO_TAB = '__none__'

function tabEntries(access: AgentAccess): TabEntry[] {
  const labelOf = (id: string | null | undefined) =>
    access.tabs.find((t) => t.id === id)?.label || id || ''
  const tabOf = (id: string | null | undefined) =>
    id && access.tabs.some((t) => t.id === id) ? id : NO_TAB
  return [
    ...access.views.map((v) => ({
      key: `data-${v.name}`,
      kind: 'Data' as const,
      label: v.name,
      detail: v.description ?? '',
      tabId: tabOf(v.tab),
      tabLabel: tabOf(v.tab) === NO_TAB ? 'Not on a tab' : labelOf(v.tab),
    })),
    ...access.charts.map((c) => ({
      key: `chart-${c.name}`,
      kind: 'Chart' as const,
      label: c.title || c.name,
      detail: c.description ?? '',
      tabId: tabOf(c.tab),
      tabLabel: tabOf(c.tab) === NO_TAB ? 'Not on a tab' : labelOf(c.tab),
    })),
    ...(access.actions ?? []).map((a) => ({
      key: `action-${a.name}`,
      kind: 'Action' as const,
      label: a.name,
      detail: a.description ?? '',
      tabId: tabOf(a.tab),
      tabLabel: tabOf(a.tab) === NO_TAB ? 'Not on a tab' : labelOf(a.tab),
    })),
    ...access.metrics.map((m) => ({
      key: `metric-${m.name}`,
      kind: 'Metric' as const,
      label: m.label || m.name,
      detail: m.description ?? '',
      tabId: tabOf(m.tab),
      tabLabel: tabOf(m.tab) === NO_TAB ? 'Not on a tab' : labelOf(m.tab),
    })),
  ]
}

const ENTRY_FACETS: Facet<TabEntry>[] = [
  { key: 'kind', label: 'Type', values: (entry) => [entry.kind] },
  { key: 'tab', label: 'Tab', values: (entry) => [entry.tabLabel] },
]

function scrollToAnchor(id: string) {
  document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function AppTabsMap({ access }: { access: AgentAccess }) {
  const [search, setSearch] = useState('')
  const [selection, setSelection] = useState<FacetSelection>({})
  const all = useMemo(() => tabEntries(access), [access])
  const visible = applyFacets(
    all.filter((entry) => matchesAllTerms([entry.label, entry.detail, entry.kind], search)),
    ENTRY_FACETS,
    selection,
  )
  const groups = [
    ...access.tabs.map((t) => ({
      id: t.id,
      title: t.label || t.id,
      lines: [t.description ?? '', `Page: ${t.path}`].filter(Boolean),
    })),
    { id: NO_TAB, title: 'Not on a tab', lines: [] as string[] },
  ]
    .map((group) => ({
      ...group,
      entries: visible.filter((entry) => entry.tabId === group.id),
    }))
    .filter((group) => group.entries.length > 0 || (group.id !== NO_TAB && !search))
  const filtering = all.length > QUICK_FILTER_THRESHOLD
  return (
    <div className="tw:flex tw:flex-col tw:gap-4 tw:pt-4">
      {filtering && (
        <PanelFilter
          search={{ label: 'Search this app', value: search, onChange: setSearch }}
          filter={{
            label: 'Filter',
            facets: ENTRY_FACETS,
            rows: all,
            selection,
            onChange: setSelection,
          }}
        />
      )}
      {groups.length === 0 ? (
        <StateView state="empty" message="Nothing matches. Clear the search or the filter." />
      ) : (
        <div className="tw:flex tw:flex-wrap tw:gap-6">
          <div className="tw:flex tw:min-w-64 tw:flex-1 tw:flex-col tw:gap-6">
            {groups.map((group) => (
              <section
                key={group.id}
                id={`aa-tab-${group.id}`}
                className="tw:flex tw:flex-col tw:gap-2"
              >
                <Described title={group.title} lines={group.lines} />
                {group.entries.length === 0 ? (
                  <span className="tw:text-sm tw:text-muted-foreground">
                    Nothing declared on this tab.
                  </span>
                ) : (
                  <ul className="tw:m-0 tw:flex tw:flex-col tw:gap-1 tw:pl-5 tw:text-sm">
                    {group.entries.map((entry) => (
                      <li key={entry.key} id={`aa-${entry.key}`}>
                        {entry.kind}: {entry.label}
                        {entry.detail ? `, ${entry.detail}` : ''}
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            ))}
          </div>
          <nav
            aria-label="Outline"
            className="tw:sticky tw:top-0 tw:flex tw:w-56 tw:shrink-0 tw:flex-col tw:gap-2 tw:self-start tw:text-sm"
          >
            {groups.map((group) => (
              <div key={group.id} className="tw:flex tw:flex-col">
                <Button
                  type="button"
                  variant="invisible"
                  className="tw:h-auto tw:justify-start tw:whitespace-normal tw:py-1 tw:text-left tw:font-medium"
                  onClick={() => scrollToAnchor(`aa-tab-${group.id}`)}
                >
                  {group.title}
                </Button>
                {group.entries.map((entry) => (
                  <Button
                    key={entry.key}
                    type="button"
                    variant="invisible"
                    className="tw:h-auto tw:justify-start tw:whitespace-normal tw:py-1 tw:pl-4 tw:text-left tw:font-normal tw:text-muted-foreground"
                    onClick={() => scrollToAnchor(`aa-${entry.key}`)}
                  >
                    {entry.label}
                  </Button>
                ))}
              </div>
            ))}
          </nav>
        </div>
      )}
    </div>
  )
}

function KnowledgeDialog({
  open,
  access,
  onClose,
}: {
  open: boolean
  access: AgentAccess
  onClose: () => void
}) {
  const [tab, setTab] = useState('about')
  return (
    <DialogShell
      open={open}
      title="What agents know about this app"
      size="wide"
      onDismiss={onClose}
      actions={
        <Button type="button" variant="secondary" onClick={onClose}>
          Close
        </Button>
      }
    >
      <Tabs
        aria-label="What agents know about this app"
        triggers={[
          { value: 'about', title: 'About' },
          ...(access.tabs.length > 0
            ? [{ value: 'tabs', title: `App tabs (${access.tabs.length})` }]
            : []),
          { value: 'metrics', title: `Metrics (${access.metrics.length})` },
          { value: 'charts', title: `Charts (${access.charts.length})` },
          { value: 'read', title: `What agents can read (${access.views.length})` },
          ...((access.actions ?? []).length > 0
            ? [{ value: 'write', title: `What agents can do (${(access.actions ?? []).length})` }]
            : []),
        ]}
        value={tab}
        onValueChange={setTab}
      >
        <TabsContent value="about">
          <div className="tw:flex tw:flex-col tw:gap-3 tw:pt-4">
            {access.about ? (
              <p className="tw:m-0 tw:text-sm">{access.about}</p>
            ) : (
              <NoDescription what="this app" />
            )}
          </div>
        </TabsContent>
        <TabsContent value="tabs">
          <AppTabsMap access={access} />
        </TabsContent>
        <TabsContent value="metrics">
          <div className="tw:flex tw:flex-col tw:gap-4 tw:pt-4">
            {access.metrics.length === 0 ? (
              <NoDescription what="metrics" />
            ) : (
              access.metrics.map((metric) => (
                <Described
                  key={metric.name}
                  title={metric.label || metric.name}
                  lines={metricLines(metric)}
                />
              ))
            )}
          </div>
        </TabsContent>
        <TabsContent value="charts">
          <div className="tw:flex tw:flex-col tw:gap-4 tw:pt-4">
            {access.charts.length === 0 ? (
              <NoDescription what="charts" />
            ) : (
              access.charts.map((chart) => (
                <Described
                  key={chart.name}
                  title={chart.title || chart.name}
                  lines={chartLines(chart)}
                />
              ))
            )}
          </div>
        </TabsContent>
        <TabsContent value="read">
          <div className="tw:flex tw:flex-col tw:gap-4 tw:pt-4">
            {access.views.length === 0 ? (
              <NoDescription what="what agents can read" />
            ) : (
              access.views.map((view) => (
                <Described key={view.name} title={view.name} lines={viewLines(view)} />
              ))
            )}
          </div>
        </TabsContent>
        <TabsContent value="write">
          <div className="tw:flex tw:flex-col tw:gap-4 tw:pt-4">
            {(access.actions ?? []).map((action) => (
              <Described key={action.name} title={action.name} lines={actionLines(action)} />
            ))}
          </div>
        </TabsContent>
      </Tabs>
    </DialogShell>
  )
}

const WARN_INK = 'tw:text-warning'
const READY_INK = 'tw:text-success'

function readyLine(allowed: { id: string }[] | null): { key: string; text: string; ink: string } {
  if (allowed === null)
    return { key: 'ready', text: 'Ready. Every agent can read this app.', ink: READY_INK }
  if (allowed.length === 0)
    return {
      key: 'ready-none',
      text: 'No agent can read this app. Pick one under Limit to these agents, or turn the limit off.',
      ink: WARN_INK,
    }
  return {
    key: 'ready',
    text: `Ready. ${pluralize(allowed.length, 'agent')} from the list can read this app.`,
    ink: READY_INK,
  }
}

function statusLines(
  access: AgentAccess,
  problems: AgentAccessProblem[],
): { key: string; text: string; ink: string }[] {
  const shown = problems.length > 0 ? problems : access.problems
  if (shown.length > 0) {
    return shown.map((problem, index) => ({
      key: `${problem.code}-${index}`,
      text: problemText(problem),
      ink: WARN_INK,
    }))
  }
  if (access.status === 'needs_description')
    return [{ key: 'needs_description', text: NEEDS_DESCRIPTION, ink: 'tw:text-muted-foreground' }]
  if (access.status === 'needs_sync')
    return [{ key: 'needs_sync', text: NEEDS_SYNC, ink: 'tw:text-muted-foreground' }]
  if (access.status === 'ready') return [readyLine(access.allowed_agents ?? null)]
  return []
}

function StatusLine({ access, problems }: { access: AgentAccess; problems: AgentAccessProblem[] }) {
  return (
    <span
      role="status"
      aria-live="polite"
      className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5 tw:text-xs"
    >
      {statusLines(access, problems).map((line) => (
        <span key={line.key} className={line.ink}>
          {line.text}
        </span>
      ))}
    </span>
  )
}

const DESCRIPTION_PREVIEW = 140

interface ChosenAgent {
  id: string
  name: string
  description: string
  editable: boolean
}

function AgentRow({ agent }: { agent: ChosenAgent }) {
  const [expanded, setExpanded] = useState(false)
  const long = agent.description.length > DESCRIPTION_PREVIEW
  const text =
    long && !expanded
      ? `${agent.description.slice(0, DESCRIPTION_PREVIEW).trimEnd()}…`
      : agent.description
  return (
    <li className="tw:flex tw:flex-col tw:gap-0.5">
      <strong className="tw:text-sm">{agent.name}</strong>
      <span className="tw:text-sm tw:text-muted-foreground">
        {agent.description ? text : 'No description yet'}
        {long && (
          <>
            {' '}
            <ButtonInline
              type="button"
              color="link"
              aria-expanded={expanded}
              onClick={() => setExpanded((open) => !open)}
            >
              {expanded ? 'Show less' : 'Show more'}
            </ButtonInline>
          </>
        )}
      </span>
      {agent.editable && (
        <span className="tw:text-xs">
          <AppLink href={`/agents?open=${encodeURIComponent(agent.id)}`}>
            {agent.description ? 'Edit agent' : 'Add description'}
          </AppLink>
        </span>
      )}
    </li>
  )
}

function AgentAudience({
  api,
  slug,
  access,
  isAdmin,
}: {
  api: ApiClient
  slug: string
  access: AgentAccess
  isAdmin: boolean
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const key = AGENT_ACCESS_QUERY_KEY(slug)
  const allowed = access.allowed_agents ?? null
  const options = useQuery({
    queryKey: ['data-app-agent-options'],
    queryFn: () => client.agentOptions(),
    retry: false,
  })
  const save = useMutation({
    meta: { errorShownInline: true },
    mutationFn: (ids: string[] | null) => client.setAllowedAgents(slug, ids),
    onSuccess: (data, ids) => {
      toast(
        ids === null
          ? 'Every agent can read this app.'
          : 'The agents that can read this app are saved.',
        'success',
      )
      if (data) queryClient.setQueryData(key, data)
      void queryClient.invalidateQueries({ queryKey: key })
    },
    onError: (error) => toast.error(`Couldn't change the agents. ${humanError(error)} Try again.`),
  })
  const picker = useMemo(
    () =>
      multiPicker([
        ...(options.data ?? []).map((a) => ({
          value: a.id,
          label: a.name,
          detail: a.slug ?? undefined,
        })),
        ...(allowed ?? [])
          .filter((a) => !(options.data ?? []).some((o) => o.id === a.id))
          .map((a) => ({ value: a.id, label: a.name })),
      ]),
    [options.data, allowed],
  )
  const selected = (allowed ?? []).map((a) => a.id)
  const chosen = (allowed ?? []).map((a) => ({
    id: a.id,
    name: a.name,
    description:
      (options.data ?? []).find((o) => o.id === a.id)?.description?.trim() ||
      a.description?.trim() ||
      '',
    editable: isAdmin || (options.data ?? []).find((o) => o.id === a.id)?.mine === true,
  }))
  const [picking, setPicking] = useState(false)
  const [keepOne, setKeepOne] = useState(false)
  const saved = allowed !== null
  const limit = save.isPending ? save.variables !== null : saved || picking
  const turn = (next: boolean) => {
    setKeepOne(false)
    if (next) {
      setPicking(true)
      return
    }
    setPicking(false)
    if (saved) save.mutate(null)
  }
  const choose = (next: string[]) => {
    if (next.length === 0) {
      setKeepOne(saved)
      return
    }
    setKeepOne(false)
    save.mutate(next, { onSuccess: () => setPicking(false) })
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <SettingRow
        label="Limit to these agents"
        description="A question asked in the app goes to the agent from this list whose description fits best. Agents outside the list cannot read the app."
        control={({ controlId, descriptionId }) => (
          <Switch
            id={controlId}
            aria-describedby={descriptionId}
            checked={limit}
            disabled={save.isPending}
            onCheckedChange={turn}
          />
        )}
      />
      {limit && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <MultiCombobox<string, PickerGroup>
            {...picker}
            aria-label="Agents that can read this app"
            value={selected}
            disabled={save.isPending || options.isPending}
            placeholder={selected.length ? 'Add another agent' : 'Search agents, then pick'}
            allowClear
            onValueChange={choose}
          />
          {!saved && selected.length === 0 && (
            <Note tone="neutral">
              Pick at least one agent. Until you do, nothing changes and every agent can still read
              this app.
            </Note>
          )}
          {keepOne && (
            <Note tone="warn">
              Keep at least one agent here, or turn off the limit so every agent can read this app.
            </Note>
          )}
          {chosen.length > 0 && (
            <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
              {chosen.map((agent) => (
                <AgentRow key={agent.id} agent={agent} />
              ))}
            </ul>
          )}
          {options.isError && (
            <Note tone="warn">{`Couldn't load your agents. ${humanError(options.error)}`}</Note>
          )}
        </div>
      )}
    </div>
  )
}

function AgentWriters({
  api,
  slug,
  access,
}: {
  api: ApiClient
  slug: string
  access: AgentAccess
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const key = AGENT_ACCESS_QUERY_KEY(slug)
  const writers = useMemo(() => access.append_agents ?? [], [access.append_agents])
  const options = useQuery({
    queryKey: ['data-app-agent-options'],
    queryFn: () => client.agentOptions(),
    retry: false,
  })
  const save = useMutation({
    meta: { errorShownInline: true },
    mutationFn: (change: { add: string[]; remove: string[] }) =>
      client.changeAppendAgents(slug, change),
    onSuccess: (data) => {
      toast("The agents that can add rows to this app's tables are saved.", 'success')
      if (data) queryClient.setQueryData(key, data)
      void queryClient.invalidateQueries({ queryKey: key })
    },
    onError: (error) => toast.error(`Couldn't change the agents. ${humanError(error)} Try again.`),
  })
  const picker = useMemo(
    () =>
      multiPicker([
        ...(options.data ?? []).map((a) => ({
          value: a.id,
          label: a.name,
          detail: a.slug ?? undefined,
        })),
        ...writers
          .filter((a) => !(options.data ?? []).some((o) => o.id === a.id))
          .map((a) => ({ value: a.id, label: a.name })),
      ]),
    [options.data, writers],
  )
  return (
    <SettingRow
      label="Agents that may add rows to this app's tables"
      description="Agents on this list can add rows to this app's tables. Reading is a separate setting."
      layout="stacked"
      control={({ controlId, descriptionId }) => (
        <div className="tw:flex tw:flex-col tw:gap-2">
          {options.isPending ? (
            <StateView state="loading" message="Loading agents…" />
          ) : options.isError ? (
            <LoadFailed what="your agents" query={options} size="inline" />
          ) : (
            <MultiCombobox<string, PickerGroup>
              {...picker}
              id={controlId}
              aria-describedby={descriptionId}
              aria-label="Agents that may add rows to this app's tables"
              value={writers.map((a) => a.id)}
              disabled={save.isPending}
              placeholder={
                writers.length
                  ? 'Add another agent'
                  : 'No agent can add rows. Search agents, then pick'
              }
              allowClear
              onValueChange={(next) => {
                const current = writers.map((a) => a.id)
                save.mutate({
                  add: next.filter((id) => !current.includes(id)),
                  remove: current.filter((id) => !next.includes(id)),
                })
              }}
            />
          )}
        </div>
      )}
    />
  )
}

export function AgentAccessBlock({
  api,
  slug,
  isAdmin,
}: {
  api: ApiClient
  slug: string
  isAdmin: boolean
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const key = AGENT_ACCESS_QUERY_KEY(slug)
  const [infoOpen, setInfoOpen] = useState(false)
  const [problems, setProblems] = useState<AgentAccessProblem[]>([])
  const query = useAgentAccessQuery(api, slug)

  const toggle = useMutation({
    meta: { errorShownInline: true },
    mutationFn: (enabled: boolean) => client.setAgentAccess(slug, enabled),
    onSuccess: (data, enabled) => {
      setProblems([])
      toast(
        enabled ? 'Agent access is on.' : 'Agent access is off. No agent can read this app.',
        'success',
      )
      void queryClient.invalidateQueries({ queryKey: key })
      if (data) queryClient.setQueryData(key, data)
    },
    onError: (error) =>
      toast.error(`Couldn't change this setting. ${humanError(error)} Try again.`),
  })

  const sync = useMutation({
    meta: { errorShownInline: true },
    mutationFn: () => client.syncAgentAccess(slug),
    onSuccess: (data) => {
      const found = data?.problems ?? []
      setProblems(found)
      void queryClient.invalidateQueries({ queryKey: key })
      if (found.length === 0) toast('The description is synced.', 'success')
    },
    onError: (error) => {
      const found = syncProblems(error)
      if (found.length > 0) setProblems(found)
      else toast.error(`Couldn't sync the description. ${humanError(error)} Try again.`)
    },
  })

  if (agentViewsSwitchedOff(query.error)) return null
  if (query.isPending) return <StateView state="loading" message="Loading agent access…" />
  if (agentAccessNeedsPostgres(query.error)) {
    return (
      <div className="tw:mt-4">
        <Note tone="neutral">
          Letting agents read this app needs the Postgres backend, which this instance does not use.
        </Note>
      </div>
    )
  }
  if (query.isError || !query.data) {
    return (
      <div className="tw:mt-4 tw:flex tw:flex-col tw:gap-2">
        <Note tone="warn">{humanError(query.error)}</Note>
        <div>
          <Button type="button" variant="secondary" onClick={() => void query.refetch()}>
            Try again
          </Button>
        </div>
      </div>
    )
  }

  const access = query.data
  const enabled = toggle.isPending ? toggle.variables === true : access.enabled
  return (
    <div className="tw:mt-6 tw:flex tw:flex-col tw:gap-3">
      <SettingRow
        label="Allow agents to read this app"
        description={HELP}
        control={({ controlId, descriptionId }) => (
          <Switch
            id={controlId}
            aria-describedby={descriptionId}
            checked={enabled}
            disabled={toggle.isPending}
            onCheckedChange={(next) => toggle.mutate(next)}
          />
        )}
      />
      {access.enabled && <AgentAudience api={api} slug={slug} access={access} isAdmin={isAdmin} />}
      <AgentWriters api={api} slug={slug} access={access} />
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-2">
        <Button
          type="button"
          variant="secondary"
          disabled={!access.enabled || sync.isPending}
          disabledReason={
            access.enabled ? undefined : 'Turn on "Allow agents to read this app" first.'
          }
          onClick={() => sync.mutate()}
        >
          {sync.isPending ? 'Syncing…' : 'Sync description'}
        </Button>
        <Button type="button" variant="secondary" onClick={() => setInfoOpen(true)}>
          What agents know
        </Button>
        {access.enabled ? (
          <StatusLine access={access} problems={problems} />
        ) : (
          <span role="status" className="tw:text-xs tw:text-muted-foreground">
            Off. No agent can read this app.
          </span>
        )}
      </div>
      <KnowledgeDialog open={infoOpen} access={access} onClose={() => setInfoOpen(false)} />
    </div>
  )
}
