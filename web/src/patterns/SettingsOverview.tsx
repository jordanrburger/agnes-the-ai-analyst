// Archetype: the front page of a large settings surface. Says what needs attention, how far
// setup has got, and gives one card per area with its health in plain words. Search covers
// every area and answers questions ("who can sign in") with a link to the right setting.
// The same archetype renders the full change history (mode "history").

import { Button, Card, Select } from '@keboola/design'
import { useState, type ReactNode } from 'react'
import type { QueryLike } from './IndexPage'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { SectionCard } from './SectionCard'
import {
  AppLink,
  AreaNav,
  HistoryList,
  plural,
  RestartBanner,
  SearchBox,
  SearchResults,
  SettingsFrame,
  useOpenTopResult,
  Tag,
  type AreaNavProps,
  type HistoryEntry,
  type RestartState,
  type SettingsSearch,
} from './settingsParts'
import './patterns.css'

export interface AttentionItem {
  id: string
  tone: 'bad' | 'warn'
  text: string
  action: string
  href: string
}

export interface SetupStep {
  id: string
  label: string
  done: boolean
  href: string
}

export interface AreaCard {
  id: string
  name: string
  about: string
  tone: 'ok' | 'warn' | 'bad' | 'off'
  summary: string
  href: string
  essentials: number
  /** Settings under Advanced; matches the area page's count. */
  more: number
  connections?: number
  operator?: boolean
}

export type LoadState = 'ready' | 'loading' | 'failed'

export interface SettingsOverviewProps<T> {
  query: QueryLike<T>
  mode?: 'overview' | 'history'
  header: (data: T) => PageHeaderProps
  nav: (data: T) => AreaNavProps
  attention: (data: T) => AttentionItem[]
  setup?: (data: T) => SetupStep[]
  areas: (data: T) => AreaCard[]
  restart?: (data: T) => RestartState
  /** The latest few changes (overview) or all of them (history). */
  history?: (data: T) => HistoryEntry[] | undefined
  historyHref?: string
  /** Whether the health checks and history have loaded; never shows an all-clear before they have. */
  loadState?: { checks: LoadState; history?: LoadState }
  search?: SettingsSearch<T>
  actions?: (data: T) => ReactNode
  loading: ReactNode
  failed?: ReactNode
}

type BodyProps<T> = Omit<SettingsOverviewProps<T>, 'query' | 'loading' | 'failed'> & { data: T }

function OverviewBody<T>({
  data,
  mode = 'overview',
  header,
  nav,
  attention,
  setup,
  areas,
  restart,
  history,
  historyHref,
  loadState = { checks: 'ready', history: 'ready' },
  search,
  actions,
}: BodyProps<T>) {
  const [query, setQuery] = useState('')
  const openTop = useOpenTopResult(data, query, search)
  const [area, setArea] = useState('all')
  const [person, setPerson] = useState('all')
  const [period, setPeriod] = useState('all')
  const restartState = restart?.(data)
  const issues = attention(data)
  const steps = setup?.(data) ?? []
  const done = steps.filter((s) => s.done).length
  const problemLinks = new Set(issues.map((a) => a.href))
  const todo: (AttentionItem & { setup?: boolean })[] = [
    ...[...issues].sort((x, y) => (x.tone === y.tone ? 0 : x.tone === 'bad' ? -1 : 1)),
    ...steps
      .filter((s) => !s.done && !problemLinks.has(s.href))
      .map((s) => ({
        id: `setup-${s.id}`,
        tone: 'warn' as const,
        text: s.label,
        action: 'Set up',
        href: s.href,
        setup: true,
      })),
  ]
  const entries = history?.(data)
  const cards = areas(data)
  const searching = !!search && query.trim() !== ''

  let content: ReactNode
  if (mode === 'history') {
    const people = [...new Set((entries ?? []).map((e) => e.who))].sort()
    const since = period === 'all' ? 0 : Date.now() - Number(period) * 24 * 60 * 60 * 1000
    const shown = (entries ?? []).filter(
      (e) =>
        (area === 'all' || (e.areas ?? []).includes(area)) &&
        (person === 'all' || e.who === person) &&
        (!since || !e.when || new Date(e.when).getTime() >= since),
    )
    const filtered = area !== 'all' || person !== 'all' || period !== 'all'
    content = (
      <SectionCard
        id="history"
        title="All changes"
        meta={entries && filtered ? `${plural(shown.length, 'change')} match` : 'Newest first'}
      >
        <div className="settings__filters">
          <Select
            aria-label="Area"
            items={[
              { value: 'all', label: 'All areas' },
              ...nav(data).areas.map((a) => ({ value: a.id, label: a.name })),
            ]}
            value={area}
            onValueChange={(v: string) => setArea(v)}
          />
          <Select
            aria-label="Person"
            items={[
              { value: 'all', label: 'Everyone' },
              ...people.map((p) => ({ value: p, label: p })),
            ]}
            value={person}
            onValueChange={(v: string) => setPerson(v)}
          />
          <Select
            aria-label="Period"
            items={[
              { value: 'all', label: 'Any time' },
              { value: '1', label: 'Last 24 hours' },
              { value: '7', label: 'Last 7 days' },
              { value: '30', label: 'Last 30 days' },
            ]}
            value={period}
            onValueChange={(v: string) => setPeriod(v)}
          />
          {filtered && (
            <Button
              variant="inline"
              size="small"
              onClick={() => {
                setArea('all')
                setPerson('all')
                setPeriod('all')
              }}
            >
              Clear filters
            </Button>
          )}
        </div>
        {loadState.history === 'failed' ? (
          <p className="settings__error" role="alert">
            Couldn't load the history. Try again in a moment.
          </p>
        ) : entries ? (
          shown.length || !filtered ? (
            <HistoryList entries={shown} />
          ) : (
            <p className="settings__hint">
              No changes match these filters in the latest {plural(entries.length, 'change')}.
            </p>
          )
        ) : (
          <p className="settings__hint">Loading…</p>
        )}
      </SectionCard>
    )
  } else if (searching && search) {
    content = <SearchResults data={data} query={query} search={search} />
  } else {
    content = (
      <>
        {/* One list: problems first, then setup steps not done yet. A step that is already a
            problem above isn't repeated. */}
        <SectionCard
          id="attention"
          title="Needs attention"
          meta={
            loadState.checks !== 'ready'
              ? undefined
              : [
                  issues.length ? plural(issues.length, 'problem') : '',
                  steps.length && done < steps.length
                    ? `setup ${done} of ${steps.length} done`
                    : '',
                ]
                  .filter(Boolean)
                  .join(' · ') || undefined
          }
        >
          {loadState.checks === 'loading' ? (
            <p className="settings__hint">Checking the server…</p>
          ) : loadState.checks === 'failed' ? (
            <p className="settings__error" role="alert">
              Couldn't run the server checks, so problems may be missing here and the area statuses
              may be out of date.
            </p>
          ) : todo.length ? (
            <ul className="settings__attention">
              {todo.map((a) => (
                <li key={a.id} data-tone={a.tone}>
                  <span>
                    {a.setup && (
                      <span className="settings__tag" data-tone="info">
                        Setup
                      </span>
                    )}{' '}
                    {a.text}
                  </span>
                  <Button variant="outline" size="small" asChild>
                    <AppLink href={a.href}>{a.action}</AppLink>
                  </Button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="settings__all-good">
              <span aria-hidden="true">✓</span> Nothing needs your attention.
            </p>
          )}
        </SectionCard>
        <section className="settings__areas" aria-label="Areas">
          {cards.map((a) => (
            <Card
              key={a.id}
              bordered
              padding="none"
              className="settings__area-card"
              data-operator={a.operator || undefined}
            >
              <AppLink href={a.href} className="settings__area-link">
                <span className="settings__area-head">
                  <strong>{a.name}</strong>
                  {(a.tone === 'bad' || a.tone === 'warn') && (
                    <Tag tone={a.tone === 'bad' ? 'danger' : 'warn'}>Needs attention</Tag>
                  )}
                  {a.operator && (
                    <span className="settings__tag" data-tone="muted">
                      For operators
                    </span>
                  )}
                </span>
                <span className="settings__area-summary">{a.summary}</span>
                <span className="settings__hint">{a.about}</span>
              </AppLink>
            </Card>
          ))}
        </section>
        {entries && entries.length > 0 && (
          <SectionCard
            id="recent"
            title="Recent changes"
            actions={
              historyHref && (
                <Button variant="inline" size="small" asChild>
                  <AppLink href={historyHref}>See all</AppLink>
                </Button>
              )
            }
          >
            <HistoryList entries={entries.slice(0, 5)} />
          </SectionCard>
        )}
      </>
    )
  }

  const h = header(data)
  return (
    <div className="settings">
      <div className="settings__layout">
        <AreaNav {...nav(data)} />
        <div className="settings__main">
          <PageHeader {...h} actions={actions?.(data)} />
          {restartState && <RestartBanner state={restartState} />}
          {search && mode === 'overview' && (
            <div className="settings__toolbar">
              <SearchBox value={query} onChange={setQuery} onSubmit={openTop} />
            </div>
          )}
          {content}
        </div>
      </div>
    </div>
  )
}

export function SettingsOverview<T>({ query, loading, failed, ...rest }: SettingsOverviewProps<T>) {
  if (query.isPending) return <SettingsFrame>{loading}</SettingsFrame>
  if (query.isError || query.data === undefined)
    return <SettingsFrame>{failed ?? loading}</SettingsFrame>
  return <OverviewBody data={query.data} {...rest} />
}
