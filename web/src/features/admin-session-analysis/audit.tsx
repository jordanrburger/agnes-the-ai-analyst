import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { IndexBody, KpiTiles, ViewTabs, type Column, type KpiTile } from '../../patterns'
import {
  FLAGGED_PAGE_SIZE,
  type Audit,
  type Corpus,
  type FacetFlag,
  type FacetRow,
  type SessionAnalysisApi,
} from './api'
import { OutcomeChip, Pager, QUALITY_LABELS, rowKey } from './conversations'
import { fmtN, pct, placementLabel } from './format'
import { FLAGS, hrefFor, type SaSearch } from './search'

export function auditTiles(audit: Audit): KpiTile[] {
  const share = (count: number) => (audit.total ? `${pct(count, audit.total)}%` : '—')
  return [
    {
      label: 'Low-confidence verdicts',
      value: share(audit.low_confidence),
      footnote: `${fmtN(audit.low_confidence)} below ${audit.low_confidence_below} confidence`,
    },
    {
      label: 'Self-contradicting',
      value: share(audit.contradictions),
      footnote: `${fmtN(audit.contradictions)} where the verdict fights the sentiment`,
    },
    {
      label: 'Unplaced',
      value: audit.taxonomy.available ? share(audit.unplaced) : '—',
      footnote: audit.taxonomy.available
        ? `${fmtN(audit.unplaced)} not in any Conversation Category yet`
        : `Needs Conversation Topics: ${audit.taxonomy.reason ?? 'the first fit has not been named yet'}`,
    },
    {
      label: 'Missing label or summary',
      value: share(audit.unlabelled),
      footnote: `${fmtN(audit.unlabelled)} the extractor left unnamed`,
    },
    {
      label: 'Model opinion only',
      value: share(audit.verdict_only),
      footnote: `${fmtN(audit.verdict_only)} with no feedback or recorded error behind them`,
    },
  ]
}

export function AuditTiles({ audit }: { audit: Audit }) {
  return <KpiTiles label="Extraction quality" tiles={auditTiles(audit)} columns={3} />
}

const CHECK_COUNTS: Record<FacetFlag, keyof Audit> = {
  low_confidence: 'low_confidence',
  contradiction: 'contradictions',
  unplaced: 'unplaced',
  unlabelled: 'unlabelled',
}

const FLAG_TONE: Record<FacetFlag, string> = {
  low_confidence: 'low confidence',
  contradiction: 'contradiction',
  unplaced: 'unplaced',
  unlabelled: 'no label',
}

function flaggedColumns(): Column<FacetRow>[] {
  return [
    {
      id: 'conversation',
      header: 'Conversation',
      cell: (row) => (
        <span className="tw:flex tw:flex-col">
          <span>{row.task_label || row.thread_id}</span>
          <small className="tw:text-muted-foreground">{`${row.source} / ${row.thread_id}`}</small>
        </span>
      ),
    },
    { id: 'category', header: 'Category', cell: placementLabel },
    {
      id: 'confidence',
      header: 'Conf.',
      cell: (row) => (row.task_success_confidence != null ? row.task_success_confidence : '—'),
    },
    {
      id: 'outcome',
      header: 'Outcome',
      cell: (row) => <OutcomeChip succeeded={row.task_succeeded} />,
    },
    {
      id: 'flags',
      header: 'Flags',
      cell: (row) => (row.flags ?? []).map((flag) => FLAG_TONE[flag]).join(', ') || '—',
    },
  ]
}

export function CheckTabs({
  audit,
  search,
  onSelect,
}: {
  audit: Audit
  search: SaSearch
  onSelect: (check: FacetFlag | undefined) => void
}) {
  return (
    <ViewTabs
      compact
      views={[
        {
          id: 'any',
          label: QUALITY_LABELS.any,
          count: audit.flagged,
          href: hrefFor({ ...search, check: undefined }),
        },
        ...FLAGS.map((flag) => ({
          id: flag,
          label: QUALITY_LABELS[flag],
          count: audit[CHECK_COUNTS[flag]] as number,
          href: hrefFor({ ...search, check: flag }),
        })),
      ]}
      activeId={search.check ?? 'any'}
      onSelect={(id) => onSelect(id === 'any' ? undefined : (id as FacetFlag))}
    />
  )
}

export function FlaggedTable({
  client,
  days,
  corpus,
  check,
  openKey,
  onOpen,
}: {
  client: SessionAnalysisApi
  days: number
  corpus: Corpus
  check: FacetFlag | undefined
  openKey: string | null
  onOpen: (row: FacetRow) => void
}) {
  const key = JSON.stringify([days, corpus, check])
  const [page, setPage] = useState({ key, offset: 0 })
  const offset = page.key === key ? page.offset : 0
  const query = useQuery({
    queryKey: ['admin-session-analysis', 'flagged', key, offset],
    queryFn: () =>
      client.facets({
        flag: check ?? 'any',
        days,
        source: corpus === 'all' ? undefined : corpus,
        limit: FLAGGED_PAGE_SIZE,
        offset,
      }),
    placeholderData: keepPreviousData,
  })
  const label = check ? FLAG_TONE[check] : 'flagged'
  return (
    <IndexBody<FacetRow>
      columns={flaggedColumns()}
      rows={query.data?.rows}
      rowKey={rowKey}
      selectedKey={openKey}
      onRowActivate={onOpen}
      state={
        query.isPending
          ? 'loading'
          : query.isError
            ? 'failed'
            : query.data.rows.length === 0
              ? 'empty'
              : 'ready'
      }
      tableClassName="ds-table"
      messages={{
        loading: 'Loading flagged conversations…',
        empty: 'Nothing flagged — every verdict is confident, consistent and categorized.',
        failed: 'Failed to load flagged conversations.',
      }}
      footer={
        query.data ? (
          <Pager
            offset={offset}
            shown={query.data.rows.length}
            total={query.data.total}
            limit={FLAGGED_PAGE_SIZE}
            busy={query.isPlaceholderData}
            noun={label}
            onChange={(next) => setPage({ key, offset: next })}
          />
        ) : null
      }
    />
  )
}

export function useAudit(
  client: SessionAnalysisApi,
  days: number,
  corpus: Corpus,
  enabled: boolean,
) {
  return useQuery({
    queryKey: ['admin-session-analysis', 'audit', days, corpus],
    queryFn: () => client.audit(days, corpus),
    enabled,
  })
}
