import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { myConnectionsApi, type ConnectBanner } from '../../features/my-connections/api'
import { authorizeHref, ConnectionCard } from '../../features/my-connections/ConnectionCard'
import { SourceCredentialCard } from '../../features/my-connections/SourceCredentialCard'
import { failureText } from '../../features/user-memory/format'
import { settingsNav, SettingsPending } from '../../features/settings/nav'
import { IndexPage, Note, StateView } from '../../patterns'

type ConnectionsSearch = {
  connected?: string
  connect_error?: string
  retry?: string
  source?: string
}

const KEY = ['my-connections'] as const

const EMPTY_TEXT =
  'You have no per-user MCP sources to connect. When an admin grants you a source that authenticates per person, it appears here.'

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined
}

function validateSearch(raw: Record<string, unknown>): ConnectionsSearch {
  return {
    connected: text(raw.connected),
    connect_error: text(raw.connect_error),
    retry: text(raw.retry),
    source: text(raw.source),
  }
}

export const Route = createFileRoute('/settings/connections')({
  validateSearch,
  pendingComponent: SettingsPending,
  component: MyConnectionsRoute,
})

function ConnectedNote({ banner, brand }: { banner: ConnectBanner; brand: string }) {
  if (!banner.connected_source) return null
  return (
    <Note tone="neutral" id="connect-ok">
      Connected <strong>{banner.connected_name || banner.connected_source}</strong> — {brand} can
      now call it as you.
    </Note>
  )
}

function ErrorNote({ banner }: { banner: ConnectBanner }) {
  if (!banner.connect_error) return null
  const action = banner.retry_source
    ? { label: 'Try again', href: authorizeHref(banner.retry_source), variant: 'primary' as const }
    : banner.connect_error_admin_fix_source
      ? {
          label: 'Register the OAuth client',
          href: `/admin/mcp-sources/${encodeURIComponent(banner.connect_error_admin_fix_source)}`,
          variant: 'primary' as const,
        }
      : undefined
  return (
    <Note tone="warn" id="connect-error" action={action}>
      Connect failed: {banner.connect_error}.
    </Note>
  )
}

function Banner({ banner, brand }: { banner: ConnectBanner; brand: string }) {
  return (
    <>
      <ConnectedNote banner={banner} brand={brand} />
      <ErrorNote banner={banner} />
    </>
  )
}

function MyConnectionsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { source: focus, ...params } = Route.useSearch()
  const client = useMemo(() => myConnectionsApi(api), [api])
  const queryClient = useQueryClient()
  const brand = bootstrap.instance.brand_short || bootstrap.instance.brand

  const list = useQuery({
    queryKey: [...KEY, params],
    queryFn: () => client.list(params),
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: KEY })

  const loaded = list.data !== undefined
  useEffect(() => {
    if (!loaded || !focus) return
    const card = document.getElementById(`source-${focus}`)
    if (!card) return
    card.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
    card.querySelector<HTMLInputElement>('input')?.focus()
  }, [loaded, focus])

  const note = (
    <Note tone="neutral">
      Your token is encrypted and used only for your own requests. Admins cannot see it, and it
      never passes through the chat. Disconnecting stops {brand} from using the token; to revoke it
      completely, revoke it in the service itself.
    </Note>
  )

  const sections = list.isPending ? (
    <StateView state="loading" message="Loading…" />
  ) : list.isError ? (
    <StateView state="failed" message={'Failed to load: ' + failureText(list.error)} />
  ) : (
    <div className="section-stack">
      {list.data.source_credentials.map((credential) => (
        <SourceCredentialCard
          key={credential.connection}
          credential={credential}
          brand={brand}
          client={client}
          onChanged={refresh}
        />
      ))}
      {list.data.sources.length === 0 && list.data.source_credentials.length === 0 ? (
        <StateView state="empty" message={EMPTY_TEXT} />
      ) : (
        list.data.sources.map((source) => (
          <ConnectionCard
            key={source.id}
            source={source}
            brand={brand}
            isAdmin={list.data.is_admin}
            client={client}
            onChanged={refresh}
          />
        ))
      )}
      {note}
    </div>
  )

  return (
    <IndexPage
      nav={settingsNav(bootstrap, 'connections')}
      header={{
        eyebrow: 'Settings',
        title: 'Connections',
        subtitle: `Connect your own accounts so ${brand} queries data as you. You see only what you are allowed to see.`,
      }}
      notice={list.data ? <Banner banner={list.data.banner} brand={brand} /> : undefined}
      sections={sections}
    />
  )
}
