import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { sectionTabsFor } from '../../bootstrap'
import { AppLink, IndexPage, LogoOrMonogram, Note, SectionTabs } from '../../patterns'
import { toast } from '../../patterns/toast'
import { AddSourcePanel, initialChoice } from '../../features/admin-data-sources/AddSourcePanel'
import { ClaudeEnterprisePanel } from '../../features/admin-data-sources/ClaudeEnterprisePanel'
import { ConfluenceServicePanel } from '../../features/admin-data-sources/ConfluenceServicePanel'
import { GoogleDrivePanel } from '../../features/admin-data-sources/GoogleDrivePanel'
import { SharePointPanel } from '../../features/admin-data-sources/SharePointPanel'
import { adminDataSourcesApi } from '../../features/admin-data-sources/api'
import { DATA_SOURCE_COLUMNS, dataSourceCard } from '../../features/admin-data-sources/columns'
import { kindLabel, searchText, sourceStatus } from '../../features/admin-data-sources/model'
import { providerLogo, providerSeed } from '../../features/admin-data-sources/providers'
import { SourceDetail } from '../../features/admin-data-sources/SourceDetail'
import { WorkspaceHelp } from '../../features/admin-data-sources/WorkspaceHelp'
import { useSourceActions } from '../../features/admin-data-sources/SourceActions'
import type { DataSource } from '../../features/admin-data-sources/types'
import { humanError } from '../../api/errorMessages'
import { brandNames } from '../../brand'
import { useValidatedSearch } from '../../useValidatedSearch'

const ADD_HREF = '/admin/data-sources?add=1'

type DataSourcesSearch = {
  q?: string
  source?: string
  add?: string | number
  from?: 'package-builder'
  sharepoint?: string
  sp?: 'scope' | 'share' | 'connect'
  claude?: 'new'
  drive?: string
  confluence?: string
}

const text = (v: unknown) => (typeof v === 'string' && v !== '' ? v : undefined)

function validateSearch(raw: Record<string, unknown>): DataSourcesSearch {
  const q = text(raw.q)
  const source = text(raw.source)
  const rawAdd = typeof raw.add === 'number' ? raw.add : text(raw.add)
  const sharepoint = rawAdd === 'sharepoint' ? 'new' : text(raw.sharepoint)
  const claude = rawAdd === 'claude_enterprise' || raw.claude === 'new' ? 'new' : undefined
  const drive = rawAdd === 'google_drive' ? 'new' : text(raw.drive)
  const confluence = rawAdd === 'confluence_service' ? 'new' : text(raw.confluence)
  const add =
    rawAdd === 'sharepoint' ||
    rawAdd === 'claude_enterprise' ||
    rawAdd === 'google_drive' ||
    rawAdd === 'confluence_service'
      ? undefined
      : rawAdd
  const sp = raw.sp === 'scope' || raw.sp === 'share' || raw.sp === 'connect' ? raw.sp : undefined
  const from = raw.from === 'package-builder' ? raw.from : undefined
  return {
    ...(sharepoint ? { sharepoint } : {}),
    ...(claude ? { claude } : {}),
    ...(drive ? { drive } : {}),
    ...(confluence ? { confluence } : {}),
    ...(sharepoint && sp ? { sp } : {}),
    ...(from ? { from } : {}),
    ...(q ? { q } : {}),
    ...(source ? { source } : {}),
    add,
  }
}

export const Route = createFileRoute('/admin/data-sources')({
  validateSearch,
  component: AdminDataSourcesRoute,
})

function AdminDataSourcesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminDataSourcesApi(api), [api])
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const queryClient = useQueryClient()
  const overview = useQuery({
    queryKey: ['admin-data-sources'],
    queryFn: client.overview,
    refetchOnMount: 'always',
    refetchInterval: (q) =>
      q.state.data?.sources.some((s) => s.file_source?.crawl_status === 'running') ? 15000 : false,
  })

  useEffect(() => {
    if (overview.error) toast('Failed to load sources: ' + humanError(overview.error), 'error')
  }, [overview.error])

  const documentTypes = overview.data?.available_document_source_types ?? []
  const canAdd = overview.data?.can_store_secrets ?? false
  const confluenceService = overview.data?.confluence_service_available === true
  const fromPackageBuilder = search.from === 'package-builder'
  const selected = search.source
    ? overview.data?.sources.find((s) => s.id === search.source)
    : undefined
  const status = selected ? sourceStatus(selected) : null
  const actions = useSourceActions(selected, client)
  const setSearch = (patch: DataSourcesSearch) =>
    void navigate({
      search: (prev) => validateSearch({ ...prev, ...patch }),
      replace: true,
      resetScroll: false,
    })

  return (
    <IndexPage<DataSource>
      header={{
        eyebrow: 'Data',
        title: 'Sources',
        subtitle: documentTypes.length ? (
          'Manage the sources for your tables and searchable documents.'
        ) : (
          <>
            Where the tables come from — the sources {brandNames(bootstrap.instance).full} pulls
            from, what it registered, and how those tables reach people. Looking to connect an MCP
            server instead? See <AppLink href="/admin/mcp-sources">MCP sources</AppLink> — the tools
            an agent calls at runtime.
          </>
        ),
        count: 'auto',
        help: <WorkspaceHelp />,
      }}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/data-sources')} />}
      primaryAction={canAdd ? { label: 'Add source', href: ADD_HREF } : undefined}
      notice={
        overview.data && !canAdd ? (
          <Note tone="warn">
            <strong>Vault key not configured.</strong> Set <code>AGNES_VAULT_KEY</code> on the
            server to add data sources here — storage tokens are stored in the encrypted server
            vault. Generate one with{' '}
            <code>
              python -c &quot;from cryptography.fernet import Fernet;
              print(Fernet.generate_key().decode())&quot;
            </code>{' '}
            then add <code>AGNES_VAULT_KEY=&lt;value&gt;</code> to your <code>.env</code> and{' '}
            <strong>restart the server</strong> — the key is read at startup, so nothing changes
            here until it is.
          </Note>
        ) : fromPackageBuilder ? (
          <Note
            tone="neutral"
            heading="You were building a data package."
            action={{ label: 'Back to the package', href: '/admin/data-packages/new' }}
          >
            Register the tables you need here, then add them to your package in the package builder.
          </Note>
        ) : undefined
      }
      cards={{ card: dataSourceCard, defaultView: 'cards', switchable: false }}
      query={{
        data: overview.data?.sources,
        isPending: overview.isPending,
        isError: overview.isError,
        error: overview.error,
      }}
      search={{
        label: 'Search sources',
        placeholder: 'Search by name or kind',
        value: search.q ?? '',
        onChange: (q) => setSearch({ q }),
        searchText,
      }}
      body={{
        columns: DATA_SOURCE_COLUMNS,
        rowKey: (s: DataSource) => s.id,
        selectedKey: selected?.id,
        messages: {
          loading: 'Loading sources…',
          empty: search.q
            ? 'No source matches — try a different search.'
            : 'No sources connected yet — Add source opens the connector picker.',
          failed: overview.error ? 'Failed to load sources: ' + overview.error.message : undefined,
        },
      }}
      aside={{
        open: selected !== undefined,
        label: 'Source details',
        onClose: () => setSearch({ source: undefined }),
        title: selected?.name ?? '',
        subtitle: selected
          ? [kindLabel(selected.source_type), selected.subtitle, status?.reason]
              .filter(Boolean)
              .join(' · ')
          : undefined,
        lead: selected ? (
          <LogoOrMonogram
            name={selected.name}
            src={providerLogo(selected.source_type)}
            seed={providerSeed(selected.source_type)}
            size={32}
          />
        ) : undefined,
        focusKey: selected?.id,
        bar: selected ? { menu: actions.menu } : undefined,
        content: selected ? (
          <SourceDetail
            key={selected.id}
            source={selected}
            actions={actions}
            client={client}
            api={api}
          />
        ) : null,
      }}
    >
      {actions.dialogs}
      {canAdd && (
        <AddSourcePanel
          open={search.add !== undefined}
          onOpenChange={(open) => {
            if (open) return
            setSearch({ add: undefined })
            void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
          }}
          client={client}
          sources={overview.data?.sources ?? []}
          availableDocumentSources={documentTypes}
          initial={initialChoice(search.add === undefined ? undefined : String(search.add))}
          brand={brandNames(bootstrap.instance).full}
          fromPackageBuilder={fromPackageBuilder}
          onSharePoint={() => setSearch({ add: undefined, sharepoint: 'new', sp: undefined })}
          sharePoint={overview.data?.sharepoint_available === true}
          onClaudeEnterprise={() => setSearch({ add: undefined, claude: 'new' })}
          onGoogleDrive={() => setSearch({ add: undefined, drive: 'new' })}
          googleDrive={overview.data?.google_drive_available === true}
          onConfluence={() => setSearch({ add: undefined, confluence: 'new' })}
          confluenceService={confluenceService}
        />
      )}
      {canAdd && (
        <GoogleDrivePanel
          open={search.drive !== undefined}
          onOpenChange={(open) => {
            if (open) return
            setSearch({ drive: undefined })
            void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
          }}
          client={client}
          uploadsShared={false}
          entry={
            search.drive && search.drive !== 'new'
              ? { kind: 'edit', connectionId: search.drive }
              : { kind: 'new' }
          }
        />
      )}
      {canAdd && confluenceService && search.confluence && (
        <ConfluenceServicePanel
          key={search.confluence}
          onClose={() => {
            setSearch({ confluence: undefined })
            void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
          }}
          client={client}
          canCreatePrivate
          viewerId={bootstrap.user.id}
          connectionId={search.confluence === 'new' ? null : search.confluence}
        />
      )}
      {canAdd && (
        <ClaudeEnterprisePanel
          open={search.claude !== undefined}
          onOpenChange={(open) => {
            if (open) return
            setSearch({ claude: undefined })
            void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
          }}
          client={client}
        />
      )}
      {canAdd && (
        <SharePointPanel
          documentPreparation={documentTypes.length > 0}
          open={search.sharepoint !== undefined}
          onOpenChange={(open) => {
            if (open) return
            setSearch({ sharepoint: undefined, sp: undefined })
            void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
          }}
          client={client}
          entry={
            search.sharepoint && search.sharepoint !== 'new'
              ? search.sp === 'connect'
                ? { kind: 'new', continueId: search.sharepoint }
                : {
                    kind: search.sp === 'share' ? 'share' : 'scope',
                    connectionId: search.sharepoint,
                  }
              : { kind: 'new' }
          }
        />
      )}
    </IndexPage>
  )
}
