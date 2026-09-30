import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ToastStack, useToasts } from '../../../components/Toaster'
import { IndexPage } from '../../../patterns'
import { storeSubmissionsApi } from '../../../features/store-submissions/api'
import { submissionColumns, type SortKey } from '../../../features/store-submissions/columns'
import { SubmissionsFilterBar } from '../../../features/store-submissions/FilterBar'
import { SubmissionsPagination } from '../../../features/store-submissions/Pagination'
import { DEFAULT_FILTERS, type SubmissionsFilters } from '../../../features/store-submissions/types'

// Built and tested but not yet flipped (web/spa-routes.json keeps this path
// `spa: false`; the Jinja twin — app/web/templates/admin_store_submissions.html
// — still serves production). The detail page,
// /admin/store/submissions/{id}, stays Jinja-only; nothing here links into
// a React route for it.
const SUBTITLE = 'Plugin / skill / agent submissions awaiting review.'

type SubmissionsSearch = Partial<SubmissionsFilters>

function str(v: unknown): string | undefined {
  return typeof v === 'string' && v !== '' ? v : undefined
}

function int(v: unknown, min: number, max = Infinity): number | undefined {
  const n = typeof v === 'number' ? v : typeof v === 'string' && v !== '' ? Number(v) : NaN
  return Number.isInteger(n) ? Math.min(max, Math.max(min, n)) : undefined
}

// Reads every one of the legacy GET-form's 9 fields
// (app/web/templates/admin_store_submissions.html) out of the URL, the same
// way /admin/store/lint reads its one boolean — so a bookmarked or shared
// queue link (a status chip, a sort column, a page) opens to the same view.
//
// Only DEFINED fields go in the result — `{...DEFAULT_FILTERS, ...search}`
// (below) has to fall back to a default for an absent field, and an object
// literal with an explicit `key: undefined` still overwrites that default on
// spread. Omitting the key instead is what makes the merge a real fallback:
// without it, an "All" facet (whose value round-trips through the URL as
// `''`, which `str()` treats as absent) could never settle — its own
// self-correcting effect (ExclusiveFacetFilter) would re-fire forever.
function validateSearch(raw: Record<string, unknown>): SubmissionsSearch {
  const order = raw.order === 'asc' ? 'asc' : raw.order === 'desc' ? 'desc' : undefined
  const out: SubmissionsSearch = {}
  const status = str(raw.status)
  const submitter = str(raw.submitter)
  const type = str(raw.type)
  const name = str(raw.name)
  const version = str(raw.version)
  const sort = str(raw.sort)
  // Clamped the way the API clamps them (limit 1–500, skip ≥ 0), so a
  // hand-edited `?limit=0` cannot reach the pagination's page arithmetic.
  const limit = int(raw.limit, 1, 500)
  const skip = int(raw.skip, 0)
  if (status !== undefined) out.status = status
  if (submitter !== undefined) out.submitter = submitter
  if (type !== undefined) out.type = type
  if (name !== undefined) out.name = name
  if (version !== undefined) out.version = version
  if (sort !== undefined) out.sort = sort
  if (order !== undefined) out.order = order
  if (limit !== undefined) out.limit = limit
  if (skip !== undefined) out.skip = skip
  return out
}

export const Route = createFileRoute('/admin/store/submissions')({
  validateSearch,
  component: StoreSubmissionsRoute,
})

function StoreSubmissionsRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => storeSubmissionsApi(api), [api])
  const { toasts, toast } = useToasts()
  const navigate = Route.useNavigate()
  const filters: SubmissionsFilters = { ...DEFAULT_FILTERS, ...validateSearch(Route.useSearch()) }

  const submissions = useQuery({
    queryKey: ['store-submissions', filters],
    queryFn: () => client.list(filters),
  })

  useEffect(() => {
    if (submissions.error) toast('Failed to load: ' + submissions.error.message, 'error')
  }, [submissions.error, toast])

  // Every filter change resets to page 1 — the legacy form's Apply submit
  // carries no `skip` field either, so a new filter always lands on page 1.
  const setFilters = (patch: Partial<SubmissionsFilters>, resetPage = true) => {
    void navigate({
      search: { ...filters, ...patch, skip: resetPage ? 0 : (patch.skip ?? filters.skip) },
    })
  }

  const onSort = (key: SortKey) => {
    const active = filters.sort === key
    // Same default-order rule as the legacy `sort_link` macro: the active
    // column flips, a newly-clicked column starts desc for "When" and asc
    // for every other column.
    const order = active
      ? filters.order === 'asc'
        ? 'desc'
        : 'asc'
      : key === 'created_at'
        ? 'desc'
        : 'asc'
    setFilters({ sort: key, order })
  }

  const items = submissions.data?.items ?? []
  const total = submissions.data?.total ?? 0
  // The JSON payload has no separate submitter-email lookup (unlike the
  // Jinja route's own enrichment) — every row on a submitter-filtered page
  // shares that submitter_id, so the already-loaded page gives a label for
  // free; falls back to the raw id (the FilterBar does the same).
  const submitterLabel =
    items.find((i) => i.submitter_id === filters.submitter)?.submitter_email ?? undefined

  return (
    <IndexPage
      header={{
        eyebrow: 'Agent Experience',
        title: 'Submissions',
        subtitle: SUBTITLE,
        actions: (
          <a className="btn btn-secondary" href="/admin/store/lint">
            Store lint
          </a>
        ),
      }}
      filter={
        <SubmissionsFilterBar
          status={filters.status}
          type={filters.type}
          name={filters.name}
          version={filters.version}
          submitter={filters.submitter}
          submitterLabel={submitterLabel}
          onStatusChange={(status) => setFilters({ status })}
          onTypeChange={(type) => setFilters({ type })}
          onNameChange={(name) => setFilters({ name })}
          onVersionChange={(version) => setFilters({ version })}
          onClearSubmitter={() => setFilters({ submitter: '' })}
        />
      }
      query={{
        data: submissions.data?.items,
        isPending: submissions.isPending,
        isError: submissions.isError,
        error: submissions.error,
      }}
      body={{
        columns: submissionColumns(filters.sort, filters.order, onSort),
        rowKey: (s) => s.id,
        tableExtraClassName: 'subs-queue',
        footer: (
          <SubmissionsPagination
            total={total}
            limit={filters.limit}
            skip={filters.skip}
            itemCount={items.length}
            onPrev={() => setFilters({ skip: Math.max(0, filters.skip - filters.limit) }, false)}
            onNext={() => setFilters({ skip: filters.skip + filters.limit }, false)}
          />
        ),
        messages: {
          loading: 'Loading submissions…',
          empty: 'No submissions match the current filter.',
          failed: submissions.error ? 'Failed to load: ' + submissions.error.message : undefined,
        },
      }}
    >
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}
