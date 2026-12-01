import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../../api/errors'
import {
  ConfirmAction,
  DisplayMenu,
  formatTimestamp,
  IndexPage,
  Pager,
  ViewTabs,
} from '../../../patterns'
import { toast } from '../../../patterns/toast'
import {
  DEFAULT_FILTERS,
  isSearching,
  MAX_OFFSET,
  PAGE_SIZE,
  sessionHref,
  sessionsApi,
  type SessionRow,
  type SessionSavedView,
  type SessionsFilters,
} from '../../../features/admin-sessions/api'
import {
  filtersFromSelection,
  ORDERINGS,
  QUICK_VIEWS,
  quickViewOf,
  selectionOf,
  sessionColumns,
  sessionFacets,
} from '../../../features/admin-sessions/columns'
import {
  AnnotateDialog,
  SaveViewDialog,
  type AnnotationConflict,
} from '../../../features/admin-sessions/dialogs'
import { describeView, fmtN } from '../../../features/admin-sessions/format'
import { SessionsIntro } from '../../../features/admin-sessions/intro'
import { humanError } from '../../../api/errorMessages'
import { useValidatedSearch } from '../../../useValidatedSearch'

type Search = Partial<SessionsFilters> & { page?: number }

const STRING_KEYS = [
  'username',
  'model',
  'source',
  'outcome',
  'review',
  'tag',
  'rating',
  'q',
] as const

function validateSearch(raw: Record<string, unknown>): Search {
  const out: Search = {}
  const window = Number(raw.window)
  if (Number.isFinite(window) && window > 0 && window !== DEFAULT_FILTERS.window)
    out.window = window
  if (raw.anchor === 'started') out.anchor = 'started'
  for (const key of STRING_KEYS) if (typeof raw[key] === 'string' && raw[key]) out[key] = raw[key]
  if (raw.only_errors === true || raw.only_errors === 'true' || raw.only_errors === '1')
    out.only_errors = true
  if (typeof raw.sort === 'string' && raw.sort && raw.sort !== DEFAULT_FILTERS.sort)
    out.sort = raw.sort
  const page = Number(raw.page)
  if (Number.isInteger(page) && page > 1) out.page = page
  return out
}

function toSearch(patch: Partial<SessionsFilters>): Search {
  const out: Search = {}
  for (const [key, value] of Object.entries(patch) as [keyof SessionsFilters, unknown][]) {
    const fallback = DEFAULT_FILTERS[key]
    Object.assign(out, { [key]: value === fallback || value === '' ? undefined : value })
  }
  return out
}

export const Route = createFileRoute('/admin/sessions/')({
  validateSearch,
  component: SessionsRoute,
})

function conflictOf(error: unknown): AnnotationConflict | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const detail = error.detail as { message?: string; current?: AnnotationConflict['current'] }
  return {
    message: detail?.message ?? 'Someone else changed this annotation.',
    current: detail?.current ?? null,
  }
}

function SessionsRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => sessionsApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = Route.useNavigate()
  const routed = useValidatedSearch(Route)
  const search = useMemo(() => validateSearch(routed), [routed])
  const filters: SessionsFilters = { ...DEFAULT_FILTERS, ...search }
  const page = search.page ?? 1
  const searching = isSearching(filters)

  const update = useCallback(
    (patch: Partial<SessionsFilters>) =>
      void navigate({
        resetScroll: false,
        search: (prev) => ({ ...prev, ...toSearch(patch), page: undefined }),
        replace: true,
      }),
    [navigate],
  )

  const rows = useQuery({
    queryKey: ['admin-sessions', 'rows', filters, page],
    queryFn: () => client.rows(filters, page),
  })
  const kpis = useQuery({
    queryKey: ['admin-sessions', 'kpis', { ...filters, q: '', sort: '' }],
    queryFn: () => client.kpis(filters),
  })
  const facets = useQuery({
    queryKey: ['admin-sessions', 'facets', filters.window, filters.anchor],
    queryFn: () => client.facets(filters),
  })
  const views = useQuery({ queryKey: ['admin-sessions', 'views'], queryFn: client.views })

  const [annotating, setAnnotating] = useState<SessionRow | null>(null)
  const [unannotating, setUnannotating] = useState<{ expected: string | null } | null>(null)
  const [conflict, setConflict] = useState<AnnotationConflict | null>(null)
  const [savingView, setSavingView] = useState(false)
  const [deleting, setDeleting] = useState<SessionSavedView | null>(null)

  const closeAnnotate = () => {
    setAnnotating(null)
    setConflict(null)
  }
  const onAnnotationError = (error: unknown) => {
    const next = conflictOf(error)
    if (next) setConflict(next)
    else
      toast(error instanceof Error ? humanError(error) : 'Could not save the annotation.', 'error')
  }
  const refreshRows = () => queryClient.invalidateQueries({ queryKey: ['admin-sessions'] })

  const saveAnnotation = useMutation({
    mutationFn: (body: Record<string, unknown>) => client.saveAnnotation(annotating!, body),
    meta: { success: 'Annotation saved.' },
    onSuccess: () => {
      closeAnnotate()
      void refreshRows()
    },
    onError: onAnnotationError,
  })
  const removeAnnotation = useMutation({
    mutationFn: (expected: string | null) => client.removeAnnotation(annotating!, expected),
    meta: { success: 'Annotation removed.' },
    onSuccess: () => {
      setUnannotating(null)
      closeAnnotate()
      void refreshRows()
    },
    onError: (error) => {
      setUnannotating(null)
      onAnnotationError(error)
    },
  })
  const saveView = useMutation({
    mutationFn: (name: string) => client.saveView(name, filters),
    meta: { success: 'View saved.' },
    onSuccess: () => {
      setSavingView(false)
      void queryClient.invalidateQueries({ queryKey: ['admin-sessions', 'views'] })
    },
    onError: (error) => toast(humanError(error), 'error'),
  })
  const deleteView = useMutation({
    mutationFn: (id: string) => client.deleteView(id),
    meta: { success: 'View deleted.' },
    onSuccess: () => {
      setDeleting(null)
      void queryClient.invalidateQueries({ queryKey: ['admin-sessions', 'views'] })
    },
    onError: (error) => toast(humanError(error), 'error'),
  })

  const result = rows.data
  const list = result?.kind === 'list' ? result.data : null
  const found = result?.kind === 'search' ? result.data : null
  const data = result?.data.rows
  const outcomesAvailable = result?.data.outcomes?.available ?? false
  const annotationsAvailable = result?.data.annotations?.available ?? false
  const selection = selectionOf(filters)
  const activeQuick = quickViewOf(filters)
  const saved = views.data ?? null
  const totalPages = list
    ? Math.min(Math.ceil(list.total / PAGE_SIZE), Math.floor(MAX_OFFSET / PAGE_SIZE) + 1)
    : 0
  const activeSaved = saved?.find((v) =>
    (Object.keys(DEFAULT_FILTERS) as (keyof SessionsFilters)[]).every(
      (key) =>
        String({ ...DEFAULT_FILTERS, ...(v.query as Partial<SessionsFilters>) }[key]) ===
        String(filters[key]),
    ),
  )

  useEffect(() => {
    if (!result) return
    const patch: Partial<SessionsFilters> = {}
    if (!outcomesAvailable && filters.outcome) patch.outcome = ''
    if (!annotationsAvailable) {
      if (filters.review) patch.review = ''
      if (filters.tag) patch.tag = ''
      if (filters.rating) patch.rating = ''
    }
    if (Object.keys(patch).length) update(patch)
  }, [
    result,
    outcomesAvailable,
    annotationsAvailable,
    filters.outcome,
    filters.review,
    filters.tag,
    filters.rating,
    update,
  ])
  const narrowed = searching || Object.keys(selection).length > 0

  const footer = (() => {
    if (found) return `Showing ${fmtN(found.rows.length)} of ${fmtN(found.search.matched)} matched`
    if (!list || list.total === 0) return null
    const first = (page - 1) * PAGE_SIZE + 1
    const last = Math.min(page * PAGE_SIZE, list.total)
    return (
      <>
        Showing {fmtN(first)}–{fmtN(last)} of {fmtN(list.total)}
        <Pager label="Sessions pages" page={page} totalPages={totalPages} />
      </>
    )
  })()

  const viewHref = (patch: Partial<SessionsFilters>) => {
    const params = new URLSearchParams()
    for (const [key, value] of Object.entries({ ...search, ...toSearch(patch), page: undefined }))
      if (value !== undefined) params.set(key, String(value))
    const query = params.toString()
    return `/admin/sessions${query ? `?${query}` : ''}`
  }

  return (
    <IndexPage
      header={{
        title: 'Analyst sessions',
        subtitle:
          'Every collected JSONL across users plus a transcript viewer with next-error navigation.',
      }}
      intro={
        <SessionsIntro
          filters={filters}
          kpis={kpis.data}
          kpisFailed={kpis.isError ? kpis : undefined}
          search={found}
          onWindow={(window) => update({ window })}
        />
      }
      views={
        <ViewTabs
          views={[
            ...QUICK_VIEWS.map((v) => ({ id: v.id, label: v.label, href: viewHref(v.patch) })),
            ...(saved ?? []).map((v) => ({
              id: `saved:${v.id}`,
              label: v.name ?? 'Untitled view',
              href: viewHref({ ...DEFAULT_FILTERS, ...(v.query as Partial<SessionsFilters>) }),
              saved: true,
            })),
          ]}
          activeId={activeSaved ? `saved:${activeSaved.id}` : (activeQuick ?? '')}
          onNew={saved ? () => setSavingView(true) : undefined}
          onEdit={(id) => setDeleting(saved?.find((v) => `saved:${v.id}` === id) ?? null)}
          onSelect={(id) => {
            const quick = QUICK_VIEWS.find((v) => v.id === id)
            const view = saved?.find((v) => `saved:${v.id}` === id)
            if (quick) update(quick.patch)
            else if (view)
              update({ ...DEFAULT_FILTERS, ...(view.query as Partial<SessionsFilters>) })
          }}
        />
      }
      search={{
        label: 'Search (id, summary or transcript)',
        placeholder: 'revenue reconciliation…',
        value: filters.q,
        onChange: (q) => update({ q }),
        server: true,
      }}
      facets={{
        label: 'Filter sessions',
        list: sessionFacets(facets.data, selection, outcomesAvailable, annotationsAvailable),
        selection,
        onChange: (next) => update(filtersFromSelection(next)),
        noun: 'session',
      }}
      display={
        <DisplayMenu
          ordering={{
            items: ORDERINGS,
            value: filters.sort,
            onChange: (sort) => update({ sort }),
          }}
          changed={filters.sort !== DEFAULT_FILTERS.sort}
          onReset={() => update({ sort: DEFAULT_FILTERS.sort })}
        />
      }
      query={{
        data,
        isPending: rows.isPending,
        isError: rows.isError,
        error: rows.error,
      }}
      body={{
        columns: sessionColumns({
          outcomesAvailable,
          annotationsAvailable,
          onAnnotate: (row) => setAnnotating(row),
        }),
        rowKey: (row) => `${row.session_dir ?? ''}/${row.session_file ?? row.session_id ?? ''}`,
        onRowActivate: (row) => void navigate({ to: sessionHref(row) }),
        footer,
        messages: {
          loading: 'Loading sessions',
          empty: narrowed
            ? 'No session matches these filters. Widen the window or clear a filter.'
            : 'No sessions were uploaded in this window.',
          failed: rows.error ? `Failed to load: ${rows.error.message}` : undefined,
        },
      }}
    >
      <AnnotateDialog
        row={annotating}
        busy={saveAnnotation.isPending || removeAnnotation.isPending}
        conflict={conflict}
        onCancel={closeAnnotate}
        onSave={(body) => saveAnnotation.mutate(body)}
        onRemove={(expected) => setUnannotating({ expected })}
      />
      <SaveViewDialog
        open={savingView}
        filters={filters}
        busy={saveView.isPending}
        onCancel={() => setSavingView(false)}
        onSave={(name) => saveView.mutate(name)}
      />
      <ConfirmAction
        open={unannotating != null}
        title="Remove the session annotation?"
        body={
          annotating
            ? `The session by ${annotating.username || annotating.session_dir || 'an unassigned user'}, started ${formatTimestamp(annotating.started_at) || 'at an unknown time'}, loses its tags, note, review and rating. They cannot be restored.`
            : ''
        }
        confirmLabel="Remove annotation"
        busy={removeAnnotation.isPending}
        onCancel={() => setUnannotating(null)}
        onConfirm={() => unannotating && removeAnnotation.mutate(unannotating.expected)}
      />
      <ConfirmAction
        open={deleting != null}
        title={`Delete the view “${deleting?.name ?? ''}”?`}
        body={deleting ? describeView(deleting.query as Record<string, unknown>) : ''}
        confirmLabel="Delete view"
        busy={deleteView.isPending}
        onCancel={() => setDeleting(null)}
        onConfirm={() => deleting?.id && deleteView.mutate(deleting.id)}
      />
    </IndexPage>
  )
}
