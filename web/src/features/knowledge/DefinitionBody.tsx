import { Button } from '@keboola/design'
import { stateAction } from '../../patterns/IndexBody'
import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import {
  AppLink,
  CodeBlock,
  CollapsibleList,
  FactList,
  KindTile,
  ReadMore,
  ResourceChip,
  ResourceGroup,
  ResourceName,
  SidePanelSection,
  StateView,
  StatusMark,
  Timestamp,
  type Fact,
  type IndexAside,
} from '../../patterns'
import { askInChat } from '../../patterns/askHandoff'
import { KIND_SINGULAR } from './definitionGroups'
import { OpenReports } from './OpenReports'
import {
  KindMeta,
  Lead,
  PanelBody,
  PanelMeta,
  ReportFooter,
  composeBar,
  type ReportOpener,
} from './panelParts'
import type { ReportTarget } from './report'
import {
  categoryLabel,
  definitionKey,
  kindInfo,
  REVIEW_WORDS,
  type DefinitionRow,
  type PackageRef,
} from './definitions'

const STALE_MS = 5 * 60_000

export function askAboutDefinition(row: DefinitionRow) {
  void askInChat(
    row.kind === 'query'
      ? `What does the ready answer “${row.name}” cover, and when should I use it?`
      : `What does “${row.name}” mean here, and how is it used?`,
  )
}

function runQuery(name: string) {
  void askInChat(`Run the ready answer “${name}” and show me the result.`)
}

function SqlDisclosure({ sql, name }: { sql: string; name: string }) {
  return (
    <CollapsibleList
      search={{ bounded: 'One disclosure that holds the SQL.' }}
      label={`SQL for ${name}`}
      items={[
        {
          id: 'sql',
          summary: 'Show SQL',
          detail: <CodeBlock code={sql} label={`SQL for ${name}`} wrap />,
        },
      ]}
    />
  )
}

function SavedQuerySql({ api, row }: { api: ApiClient; row: DefinitionRow }) {
  const detail = useQuery({
    queryKey: ['knowledge', 'definitions', 'query-sql', row.id] as const,
    queryFn: () =>
      unwrap(
        api.GET('/api/certified-queries/{query_id}', { params: { path: { query_id: row.id } } }),
      ) as Promise<{ sql?: string | null }>,
    staleTime: STALE_MS,
  })
  if (detail.isPending) return <StateView state="loading" message="Loading the query" />
  if (detail.isError)
    return (
      <StateView
        state="failed"
        message="The query couldn’t be loaded."
        action={stateAction('failed', undefined, undefined, () => void detail.refetch())}
      />
    )
  const sql = (detail.data.sql ?? '').trim()
  return sql ? <SqlDisclosure sql={sql} name={row.name} /> : null
}

function MetricCalculation({ api, row }: { api: ApiClient; row: DefinitionRow }) {
  const detail = useQuery({
    queryKey: ['knowledge', 'definitions', 'metric-detail', row.id] as const,
    queryFn: () =>
      unwrap(
        api.GET('/api/metrics/{metric_id}', { params: { path: { metric_id: row.id } } }),
      ) as Promise<{
        expression?: string | null
        notes?: string[] | null
        sql?: string | null
      }>,
    staleTime: STALE_MS,
  })
  if (detail.isPending)
    return (
      <SidePanelSection title="How it’s calculated">
        <StateView state="loading" message="Loading the calculation" />
      </SidePanelSection>
    )
  if (detail.isError)
    return (
      <SidePanelSection title="How it’s calculated">
        <StateView
          state="failed"
          message="The calculation couldn’t be loaded."
          action={stateAction('failed', undefined, undefined, () => void detail.refetch())}
        />
      </SidePanelSection>
    )
  const formula = (detail.data.expression ?? '').trim()
  const rules = (detail.data.notes ?? []).map((note) => note.trim()).filter(Boolean)
  const sql = (detail.data.sql ?? '').trim()
  if (!formula && rules.length === 0 && !sql) return null
  return (
    <SidePanelSection title="How it’s calculated">
      <div className="tw:flex tw:flex-col tw:gap-3">
        {formula ? <CodeBlock code={formula} label={`Formula for ${row.name}`} wrap /> : null}
        {rules.length > 0 ? (
          <ul className="tw:m-0 tw:flex tw:list-disc tw:flex-col tw:gap-1 tw:pl-5">
            {rules.map((rule) => (
              <li key={rule}>{rule}</li>
            ))}
          </ul>
        ) : null}
        {sql ? <SqlDisclosure sql={sql} name={row.name} /> : null}
      </div>
    </SidePanelSection>
  )
}

export interface DefinitionContext {
  api: ApiClient
  rows: readonly DefinitionRow[]
  usedIn: readonly PackageRef[]
  usagePending: boolean
  hrefFor: (key: string) => string
  onOpen?: (key: string) => void
  report?: ReportOpener
  viewerId?: string | null
}

function ownerFacts(row: DefinitionRow, viewerId: string | null): Fact[] {
  if (row.kind === 'term') return []
  const mine = viewerId !== null && row.ownerId === viewerId
  const facts: Fact[] = [{ label: 'Owner', value: mine ? 'You' : (row.owner ?? 'No owner yet') }]
  if (row.review === 'agreed') {
    const verb = row.kind === 'metric' ? 'Approved' : 'Certified'
    const when = row.approvedAt ? (
      <Timestamp value={row.approvedAt} mode="absolute" dateOnly />
    ) : null
    facts.push(
      row.approver
        ? {
            label: `${verb} by`,
            value: (
              <>
                {row.approver}
                {when ? <>, {when}</> : null}
              </>
            ),
          }
        : { label: verb, value: when ?? 'Yes' },
    )
  } else if (row.review === 'out_of_date') {
    facts.push({ label: 'Out of date', value: row.lapse ?? 'It needs a new review.', tone: 'warn' })
  }
  return facts
}

export function definitionMark(row: DefinitionRow) {
  return (
    row.status ?? (row.kind === 'term' ? { tone: 'draft' as const, label: 'Not reviewed' } : null)
  )
}

export function definitionFacts(row: DefinitionRow, viewerId: string | null = null): Fact[] {
  const facts: (Fact | null)[] = [
    ...ownerFacts(row, viewerId),
    row.model
      ? {
          label: 'Semantic model',
          value: <AppLink href={row.model.href}>{row.model.name}</AppLink>,
        }
      : null,
    ...row.facts,
    row.synonyms.length ? { label: 'Also called', value: row.synonyms.join(', ') } : null,
    row.updated
      ? { label: 'Updated', value: <Timestamp value={row.updated} mode="absolute" dateOnly /> }
      : null,
  ]
  return facts.filter((f): f is Fact => f !== null)
}

export function DefinitionBody({
  row,
  ctx,
  omitFacts = false,
}: {
  row: DefinitionRow
  ctx: DefinitionContext
  omitFacts?: boolean
}) {
  const byKey = new Map(ctx.rows.map((r) => [r.key, r]))
  const queries =
    row.kind === 'metric' ? ctx.rows.filter((r) => r.kind === 'query' && r.metricId === row.id) : []
  const builtOn = row.metricId ? byKey.get(definitionKey('metric', row.metricId)) : undefined
  const seeAlso = [
    ...new Set(
      row.seeAlso
        .map(
          (id) =>
            byKey.get(definitionKey('term', id)) ??
            ctx.rows.find((r) => r.glossary?.id === id && r.key !== row.key),
        )
        .filter((r): r is DefinitionRow => r !== undefined),
    ),
  ]
  const shown = omitFacts ? [] : definitionFacts(row, ctx.viewerId ?? null)
  return (
    <PanelBody>
      <OpenReports api={ctx.api} target={definitionReportTarget(row)} />
      <Lead text={row.summary} title={row.name} lines={5} />
      {shown.length > 0 && <FactList facts={shown} layout="properties" />}
      {row.glossary ? (
        <SidePanelSection title="Glossary says">
          <ReadMore lines={4}>{row.glossary.text}</ReadMore>
        </SidePanelSection>
      ) : null}
      {row.kind === 'metric' ? <MetricCalculation api={ctx.api} row={row} /> : null}
      {row.kind === 'query' ? (
        <SidePanelSection title="How it’s calculated">
          <div className="tw:flex tw:flex-col tw:items-start tw:gap-3">
            <SavedQuerySql api={ctx.api} row={row} />
            <Button type="button" variant="primary" size="small" onClick={() => runQuery(row.name)}>
              Run in chat
            </Button>
          </div>
        </SidePanelSection>
      ) : null}
      {queries.length > 0 ? (
        <SidePanelSection title="Certified queries">
          <ActivityRows rows={queries} ctx={ctx} run />
        </SidePanelSection>
      ) : null}
      {builtOn ? (
        <SidePanelSection title="Built on">
          <ActivityRows rows={[builtOn]} ctx={ctx} />
        </SidePanelSection>
      ) : null}
      {seeAlso.length > 0 ? (
        <SidePanelSection title="See also">
          <ResourceGroup label="Terms">
            {seeAlso.map((t) => (
              <ResourceChip
                key={t.key}
                kind="metric"
                glyph={kindInfo(t.kind).glyph}
                name={t.name}
                href={ctx.hrefFor(t.key)}
                neutral
              />
            ))}
          </ResourceGroup>
        </SidePanelSection>
      ) : null}
      {row.kind === 'metric' || row.kind === 'term' ? (
        <SidePanelSection title="Used in">
          {ctx.usagePending ? (
            <StateView state="loading" message="Finding the data packages that use it" />
          ) : ctx.usedIn.length === 0 ? (
            <StateView state="empty" message="No data you can open uses it yet." />
          ) : (
            <ResourceGroup label="Data packages">
              {ctx.usedIn.map((p) => (
                <ResourceChip key={p.slug} kind="data" name={p.name} href={p.href} size="md" />
              ))}
            </ResourceGroup>
          )}
        </SidePanelSection>
      ) : null}
      <ReportFooter report={ctx.report} target={definitionReportTarget(row)} />
    </PanelBody>
  )
}

function ActivityRows({
  rows,
  ctx,
  run,
}: {
  rows: readonly DefinitionRow[]
  ctx: DefinitionContext
  run?: boolean
}) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {rows.map((r) => {
        const info = kindInfo(r.kind)
        return (
          <div key={r.key} className="tw:flex tw:items-start tw:gap-2">
            <div className="tw:min-w-0 tw:flex-1">
              <ResourceName
                kind={info.glyph}
                tone={info.tone}
                title={r.name}
                href={ctx.hrefFor(r.key)}
                linkProps={
                  ctx.onOpen
                    ? {
                        onClick: (event) => {
                          if (
                            event.metaKey ||
                            event.ctrlKey ||
                            event.shiftKey ||
                            event.button !== 0
                          )
                            return
                          event.preventDefault()
                          ctx.onOpen?.(r.key)
                        },
                      }
                    : undefined
                }
                meta={<KindMeta kind={KIND_SINGULAR[r.kind]} text={r.summary} title={r.name} />}
                badge={
                  r.status && r.status.label !== REVIEW_WORDS.not_reviewed ? (
                    <StatusMark tone={r.status.tone} label={r.status.label} />
                  ) : undefined
                }
              />
            </div>
            {run ? (
              <Button
                type="button"
                variant="invisible"
                size="small"
                onClick={() => runQuery(r.name)}
              >
                Run in chat
              </Button>
            ) : null}
          </div>
        )
      })}
    </div>
  )
}

const REPORT_TYPES = { metric: 'metric', term: 'glossary_term', query: 'certified_query' } as const

export function definitionReportTarget(row: DefinitionRow): ReportTarget {
  return {
    type: REPORT_TYPES[row.kind],
    id: row.id,
    name: row.name,
    ...(row.review === 'agreed' ? { hide: ['define' as const] } : {}),
  }
}

export function definitionSubtitle(row: DefinitionRow): string {
  return row.category
    ? `${KIND_SINGULAR[row.kind]} · ${categoryLabel(row.category)}`
    : KIND_SINGULAR[row.kind]
}

export function definitionAside({
  row,
  ctx,
  onClose,
  report,
}: {
  row: DefinitionRow | undefined
  ctx: DefinitionContext
  onClose: () => void
  report?: ReportOpener
}): IndexAside {
  if (!row) return { open: false, label: 'Definition', onClose, title: '', content: null }
  return {
    open: true,
    label: 'Definition',
    onClose,
    title: row.name,
    lead: <KindTile kind={kindInfo(row.kind).glyph} tone={kindInfo(row.kind).tone} size={40} />,
    subtitle: <PanelMeta meta={definitionSubtitle(row)} status={definitionMark(row)} />,
    focusKey: row.key,
    bar: {
      ...composeBar({
        onAsk: () => askAboutDefinition(row),
        report,
        target: definitionReportTarget(row),
        fullPage: row.href,
        link: row.href,
      }),
    },
    content: <DefinitionBody row={row} ctx={{ ...ctx, report }} />,
  }
}
