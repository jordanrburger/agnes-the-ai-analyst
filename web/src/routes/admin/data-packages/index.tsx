import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { sectionTabsFor } from '../../../bootstrap'
import { IndexPage, IndexSection, Note, SectionTabs, type FacetSelection } from '../../../patterns'
import { overviewApi } from '../../../features/data-packages-index/api'
import {
  DOMAIN_COLUMNS,
  DOMAIN_FACETS,
  matchesDomain,
  matchesPackage,
  PACKAGE_ACTIONS_COLUMN,
  PACKAGE_COLUMNS,
  PACKAGE_FACETS,
  packageRowActions,
} from '../../../features/data-packages-index/columns'

export const Route = createFileRoute('/admin/data-packages/')({ component: DataPackagesIndexRoute })

/** The section head's readout, `.apg-sechead__count`: "{n} package(s)", as the
    template pluralises it (`admin_data_packages.html` lines 128, 316). Unlike
    the toolbar count it always reads the unfiltered total, and while loading
    it reads "0 <noun>s" — the head renders before the list ever does. */
function headCount(n: number, noun: string): string {
  return `${n} ${noun}${n === 1 ? '' : 's'}`
}

// The React twin of admin_data_packages.html, which keeps serving at
// /_legacy/admin/data-packages for comparison. One IndexPage in
// `sections` mode: Data Packages and Memory Domains, each its own IndexSection,
// with the "tables outside a package" strip above both, exactly as the Jinja
// page's `.apg-strip--warn`.
function DataPackagesIndexRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => overviewApi(api), [api])
  const q = useQuery({ queryKey: ['data-packages-overview'], queryFn: () => client.get() })
  const [pkgTerm, setPkgTerm] = useState('')
  const [pkgSel, setPkgSel] = useState<FacetSelection>({})
  const [domTerm, setDomTerm] = useState('')
  const [domSel, setDomSel] = useState<FacetSelection>({})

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
              label: 'Assign these tables →',
              href: '/admin/tables?unpackaged=1',
              variant: 'primary',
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
      sections={
        <>
          <IndexSection
            title="Data Packages"
            meta={headCount(q.data?.packages.length ?? 0, 'package')}
            actions={
              <>
                <a
                  className="btn btn-secondary btn-sm"
                  href="/admin/tables?group_by_bucket=1"
                  title="Create one package per distinct bucket and assign its tables"
                >
                  Suggest packages by bucket
                </a>
                <a className="btn btn-primary btn-sm" href="/admin/data-packages/new?from=admin">
                  + New package
                </a>
              </>
            }
            className="adp-section"
            query={packagesQuery}
            toolbarLabel="Search and filter data packages"
            search={{
              label: 'Search data packages',
              placeholder: 'Search packages…',
              value: pkgTerm,
              onChange: setPkgTerm,
              matches: matchesPackage,
            }}
            facets={{
              label: 'Filter data packages',
              list: PACKAGE_FACETS,
              selection: pkgSel,
              onChange: setPkgSel,
            }}
            count={{ noun: 'package' }}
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
            meta={headCount(q.data?.domains.length ?? 0, 'domain')}
            className="adp-section"
            query={domainsQuery}
            toolbarLabel="Search and filter memory domains"
            search={{
              label: 'Search memory domains',
              placeholder: 'Search memory domains…',
              value: domTerm,
              onChange: setDomTerm,
              matches: matchesDomain,
            }}
            facets={{
              label: 'Filter memory domains',
              list: DOMAIN_FACETS,
              selection: domSel,
              onChange: setDomSel,
            }}
            count={{ noun: 'domain' }}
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
