import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { sectionTabsFor } from '../../../bootstrap'
import {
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

type DataPackagesSearch = { group?: string; order?: string }

function validateSearch(raw: Record<string, unknown>): DataPackagesSearch {
  return {
    ...(typeof raw.group === 'string' && raw.group !== '' ? { group: raw.group } : {}),
    ...(typeof raw.order === 'string' && raw.order !== '' ? { order: raw.order } : {}),
  }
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
  const { group, order } = Route.useSearch()
  const setDisplay = (next: DataPackagesSearch) =>
    void navigate({ search: (prev) => ({ ...prev, ...next }), replace: true })
  const [term, setTerm] = useState('')
  const [selection, setSelection] = useState<FacetSelection>({})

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
          { label: 'New memory domain', href: '/admin/corporate-memory' },
        ],
      }}
      secondaryAction={{
        label: 'Suggest packages by bucket',
        href: '/admin/tables?group_by_bucket=1',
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
            nothingFound: 'Nothing matches these filters.',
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
            name: 'Packages',
            noun: 'package',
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
            noun: 'domain',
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
            title="Data Packages"
            sectionId="packages"
            className="adp-section"
            query={packagesQuery}
            empty={
              <div className="empty-state">
                <h3>No Data Packages yet</h3>
                <p>
                  A package is the unit an analyst receives — group related tables, share the
                  package with a team, and it lands in their workspace.
                </p>
                <p>
                  <a className="btn btn-primary btn-sm" href="/admin/data-packages/new?from=admin">
                    Create the first one
                  </a>
                </p>
              </div>
            }
            nothingFound={<div className="adp-noresults">No packages match these filters.</div>}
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
            title="Memory Domains"
            sectionId="domains"
            className="adp-section"
            query={domainsQuery}
            empty={
              <div className="empty-state">
                <h3>No Memory Domains yet</h3>
                <p>
                  Create one from <a href="/admin/corporate-memory">/admin/corporate-memory</a>.
                </p>
              </div>
            }
            nothingFound={
              <div className="adp-noresults">No memory domains match these filters.</div>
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
