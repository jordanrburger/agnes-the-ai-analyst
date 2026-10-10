import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { sectionTabsFor } from '../../../bootstrap'
import {
  GROUP_BY_KIND,
  GROUP_BY_NONE,
  IndexPage,
  IndexSection,
  Note,
  SectionTabs,
  flatList,
  sharedSection,
  type FacetSelection,
} from '../../../patterns'
import { overviewApi } from '../../../features/data-packages-index/api'
import {
  DOMAIN_COLUMNS,
  DOMAIN_FACETS,
  matchesDomain,
  FLAT_COLUMNS,
  FLAT_GROUPINGS,
  FLAT_ORDERINGS,
  flatDomain,
  flatPackage,
  flatRowActions,
  type FlatEntry,
  matchesPackage,
  PACKAGE_ACTIONS_COLUMN,
  PACKAGE_COLUMNS,
  PACKAGE_FACETS,
  packageRowActions,
} from '../../../features/data-packages-index/columns'

const FACET_KEYS = ['shared', 'contents', 'tier', 'cat'] as const
type FacetKey = (typeof FACET_KEYS)[number]

type DataPackagesSearch = { group?: string; order?: string; q?: string } & Partial<
  Record<FacetKey, string>
>

const nonEmpty = (raw: unknown) => (typeof raw === 'string' && raw !== '' ? raw : undefined)

const GROUPS = new Set([GROUP_BY_KIND, GROUP_BY_NONE, ...FLAT_GROUPINGS.map((g) => g.id)])
const ORDERS = new Set(FLAT_ORDERINGS.map((o) => o.id))

function validateSearch(raw: Record<string, unknown>): DataPackagesSearch {
  const out: DataPackagesSearch = {}
  for (const key of ['q', ...FACET_KEYS] as const) {
    const value = nonEmpty(raw[key])
    if (value !== undefined) out[key] = value
  }
  // Set even when unknown: the root route passes raw params through, so a
  // missing key here would let `?group=bogus` reach the page.
  const group = nonEmpty(raw.group)
  out.group = group !== undefined && GROUPS.has(group) ? group : undefined
  const order = nonEmpty(raw.order)
  out.order = order !== undefined && ORDERS.has(order) ? order : undefined
  return out
}

// A comma separates values; a value's own comma or backslash is escaped.
const joinValues = (values: readonly string[]) =>
  values.length > 0
    ? values.map((v) => v.replace(/\\/g, '\\\\').replace(/,/g, '\\,')).join(',')
    : undefined

function splitValues(raw: string): string[] {
  const out: string[] = []
  let current = ''
  for (let i = 0; i < raw.length; i++) {
    const ch = raw[i]
    if (ch === '\\' && i + 1 < raw.length) current += raw[++i]
    else if (ch === ',') {
      out.push(current)
      current = ''
    } else current += ch
  }
  out.push(current)
  return out.filter((v) => v !== '')
}

function selectionOf(search: DataPackagesSearch): FacetSelection {
  const sel: Record<string, string[]> = {}
  for (const key of FACET_KEYS) {
    const raw = search[key]
    if (raw) sel[key] = splitValues(raw)
  }
  return sel
}

export const Route = createFileRoute('/admin/data-packages/')({
  validateSearch,
  component: DataPackagesIndexRoute,
})

function DataPackagesIndexRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => overviewApi(api), [api])
  const q = useQuery({ queryKey: ['data-packages-overview'], queryFn: () => client.get() })
  const navigate = Route.useNavigate()
  const search = Route.useSearch()
  const { group, order } = search
  const setDisplay = (next: DataPackagesSearch) =>
    void navigate({ search: (prev) => ({ ...prev, ...next }), replace: true })
  const term = search.q ?? ''
  const setTerm = (q: string) => setDisplay({ q: q === '' ? undefined : q })
  const selection = useMemo(() => selectionOf(search), [search])
  const setSelection = (next: FacetSelection) =>
    setDisplay(Object.fromEntries(FACET_KEYS.map((k) => [k, joinValues(next[k] ?? [])])))

  const packagesQuery = {
    data: q.data?.packages,
    isPending: q.isPending,
    isError: q.isError,
    error: q.error,
  }
  const domainsQuery = {
    data: q.data?.domains,
    isPending: q.isPending,
    isError: q.isError,
    error: q.error,
  }
  const unpackaged = q.data?.unpackaged_tables ?? []
  // One request feeds both lists, so a failure reads in both — without it a
  // failed load would look like an instance with nothing on it.
  const failed = q.error ? 'Failed to load: ' + q.error.message : undefined

  return (
    <IndexPage
      header={{
        title: 'Data',
        subtitle:
          'Every Data Package and Memory Domain on this instance — what each one carries, and who can use it.',
      }}
      notice={
        unpackaged.length > 0 && (
          <Note
            tone="warn"
            action={{
              label: 'Assign these tables',
              href: '/admin/tables?unpackaged=1',
            }}
          >
            <strong>
              {unpackaged.length} {unpackaged.length === 1 ? 'table' : 'tables'} in no package
            </strong>{' '}
            — tables reach analysts only through a data package, so these are registered and syncing
            but nobody can pull them.
          </Note>
        )
      }
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/data-packages')} />}
      primaryAction={{
        label: 'New',
        menu: [
          { label: 'New package', href: '/admin/data-packages/new?from=admin' },
          {
            label: 'New memory domain',
            href: '/admin/corporate-memory',
            hint: 'Opens Corporate memory, where memory domains are created',
          },
        ],
      }}
      secondaryAction={{
        label: 'Suggest packages by bucket',
        href: '/admin/tables?group_by_bucket=1',
        hint: 'Create one package per distinct bucket and assign its tables',
      }}
      sharedToolbar={{
        search: {
          label: 'Search data packages and memory domains',
          placeholder: 'Search packages and memory domains…',
          value: term,
          onChange: setTerm,
        },
        facets: {
          label: 'Filter data packages and memory domains',
          selection,
          onChange: setSelection,
        },
        flat: flatList<FlatEntry>({
          columns: FLAT_COLUMNS,
          rowKey: (e) => e.id,
          rowActions: flatRowActions,
          pinnedActions: true,
          actionsColumn: PACKAGE_ACTIONS_COLUMN,
          tableExtraClassName: 'adp-table',
          groupings: FLAT_GROUPINGS,
          orderings: FLAT_ORDERINGS,
          messages: {
            loading: 'Loading data packages and memory domains…',
            empty: 'No data packages or memory domains yet.',
            nothingFound: 'Nothing matches your search or filters.',
            failed,
          },
          grouping: group ?? 'kind',
          onGroupingChange: (next) => setDisplay({ group: next === 'kind' ? undefined : next }),
          ordering: order ?? FLAT_ORDERINGS[0]?.id,
          onOrderingChange: (next) =>
            setDisplay({ order: next === FLAT_ORDERINGS[0]?.id ? undefined : next }),
        }),
        sections: [
          sharedSection({
            id: 'packages',
            name: 'Data packages',
            noun: 'data package',
            rows: q.data?.packages,
            isPending: q.isPending,
            isError: q.isError,
            toFlat: flatPackage,
            facets: PACKAGE_FACETS,
            matches: matchesPackage,
          }),
          sharedSection({
            id: 'domains',
            name: 'Memory domains',
            noun: 'memory domain',
            rows: q.data?.domains,
            isPending: q.isPending,
            isError: q.isError,
            toFlat: flatDomain,
            facets: DOMAIN_FACETS,
            matches: matchesDomain,
          }),
        ],
      }}
      sections={
        <>
          <IndexSection
            title="Data packages"
            sectionId="packages"
            className="adp-section"
            query={packagesQuery}
            empty={
              <div className="empty-state">
                <h3>No data packages yet</h3>
                <p>
                  A package is the unit an analyst receives — group related tables, share the
                  package with a team, and it lands in their workspace.
                </p>
                <p>Create one with New at the top of the page.</p>
              </div>
            }
            nothingFound={
              <div className="adp-noresults">No data packages match your search or filters.</div>
            }
            body={{
              columns: PACKAGE_COLUMNS,
              rowKey: (r) => r.id,
              rowActions: packageRowActions,
              pinnedActions: true,
              tableExtraClassName: 'adp-table',
              actionsColumn: PACKAGE_ACTIONS_COLUMN,
              messages: { loading: 'Loading data packages…', empty: '', failed },
            }}
          />
          <IndexSection
            title="Memory domains"
            sectionId="domains"
            className="adp-section"
            query={domainsQuery}
            empty={
              <div className="empty-state">
                <h3>No memory domains yet</h3>
                <p>
                  Create one in <a href="/admin/corporate-memory">Corporate memory</a>.
                </p>
              </div>
            }
            nothingFound={
              <div className="adp-noresults">No memory domains match your search or filters.</div>
            }
            body={{
              columns: DOMAIN_COLUMNS,
              rowKey: (r) => r.id,
              tableExtraClassName: 'adp-table',
              messages: { loading: 'Loading memory domains…', empty: '', failed },
            }}
          />
        </>
      }
    />
  )
}
