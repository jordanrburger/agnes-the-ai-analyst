import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { IndexSection, Note, StatusMark, relativeAgo, type FacetSelection } from '../../patterns'
import { workflowsApi } from './api'
import { MAINTENANCE, jobFailed, jobGroups, jobSearchText } from './builtInJobs'
import { BUILT_IN_JOBS_KEY } from './keys'
import {
  BUILT_IN_JOBS_DOC,
  BuiltInJobsEmpty,
  JOB_FACETS,
  builtInJobColumns,
} from './ServiceWorkflows'
import { splitList } from './listState'

export interface BuiltInJobsSearch {
  jq?: string
  area?: string
  result?: string
}

const NONE_COLLAPSED: ReadonlySet<string> = new Set()
const MAINTENANCE_COLLAPSED: ReadonlySet<string> = new Set([MAINTENANCE])

export function validateBuiltInJobsSearch(raw: Record<string, unknown>): BuiltInJobsSearch {
  const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
  return {
    ...(text(raw.jq) && { jq: text(raw.jq) }),
    ...(text(raw.area) && { area: text(raw.area) }),
    ...(text(raw.result) && { result: text(raw.result) }),
  }
}

export function BuiltInJobsSection({
  api,
  search,
  onSearchChange,
}: {
  api: ApiClient
  search: BuiltInJobsSearch
  onSearchChange: (patch: Partial<BuiltInJobsSearch>) => void
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const jobs = useQuery({ queryKey: BUILT_IN_JOBS_KEY, queryFn: client.builtInJobs })
  const columns = useMemo(() => builtInJobColumns(), [])
  const rows = jobs.data?.rows
  const [collapsed, setCollapsed] = useState<ReadonlySet<string> | null>(null)
  const [folded, setFolded] = useState(true)
  const [foldedWhileNarrowed, setFoldedWhileNarrowed] = useState<string | null>(null)
  const failed = rows?.filter(jobFailed).length ?? 0
  const narrowed = Boolean(search.jq || search.area || search.result)
  const narrowing = JSON.stringify([search.jq, search.area, search.result])
  const listed = jobs.data?.reported === true && (rows?.length ?? 0) > 0
  const sectionFolded = !listed ? false : narrowed ? foldedWhileNarrowed === narrowing : folded
  const fold = (next: boolean) =>
    narrowed ? setFoldedWhileNarrowed(next ? narrowing : null) : setFolded(next)
  const maintenanceFailed = rows?.some((row) => row.area === MAINTENANCE && jobFailed(row))
  const shownCollapsed: ReadonlySet<string> = narrowed
    ? NONE_COLLAPSED
    : (collapsed ?? (maintenanceFailed ? NONE_COLLAPSED : MAINTENANCE_COLLAPSED))
  const selection: FacetSelection = {
    area: splitList(search.area),
    result: splitList(search.result),
  }
  const stale = jobs.data?.reported && jobs.data.stale && jobs.data.seen_at

  return (
    <>
      {stale ? (
        <Note
          role="status"
          tone="warn"
          action={{ label: 'How the list is filled', href: BUILT_IN_JOBS_DOC }}
        >
          The scheduler last reported {relativeAgo(jobs.data!.seen_at!)}. Its jobs may not be
          running.
        </Note>
      ) : null}
      <IndexSection
        title="Built-in jobs"
        anchorId="built-in-jobs"
        folded={sectionFolded}
        onFoldedChange={fold}
        actions={failed > 0 ? <StatusMark tone="failed" label={`${failed} failed`} /> : undefined}
        query={{
          data: rows,
          isPending: jobs.isPending,
          isError: jobs.isError,
          error: jobs.error,
        }}
        search={{
          label: 'Search built-in jobs',
          placeholder: 'Search by name or area',
          value: search.jq ?? '',
          onChange: (next) => onSearchChange({ jq: next.trim() === '' ? undefined : next }),
          searchText: jobSearchText,
        }}
        facets={{
          label: 'Filter built-in jobs',
          list: JOB_FACETS,
          selection,
          onChange: (next: FacetSelection) =>
            onSearchChange({
              area: (next.area ?? []).join(',') || undefined,
              result: (next.result ?? []).join(',') || undefined,
            }),
        }}
        empty={<BuiltInJobsEmpty reported={jobs.data?.reported === true} />}
        nothingFound="No built-in jobs match your search or filters."
        body={{
          columns,
          rowKey: (row) => row.name,
          groups: (list) => jobGroups(list, 'name'),
          collapsed: shownCollapsed,
          onCollapsedChange: setCollapsed,
          messages: {
            loading: 'Loading built-in jobs…',
            empty: '',
            failed: jobs.error ? 'Failed to load: ' + humanError(jobs.error) : undefined,
          },
        }}
      />
    </>
  )
}
