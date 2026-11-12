import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { authorizeHref, ConnectionSignIn } from '../my-connections/ConnectionCard'
import { myConnectionsApi, type ConnectBanner, type ConnectionSource } from '../my-connections/api'
import { failureText } from '../user-memory/format'
import { Note, SidePanelSection, SignInStatus, StateView, type SignInState } from '../../patterns'
import { KEYS } from './api'
import type { Entry } from './types'

export interface ConnectReturn {
  connected?: string
  connect_error?: string
  retry?: string
}

const MY_CONNECTIONS = ['my-connections'] as const

export const needsPersonalSignIn = (entry: Entry) => entry.connection?.scope === 'per_user'

function signInState(source: ConnectionSource): SignInState {
  if (source.has_secret) return 'connected'
  return source.stored ? 'expired' : 'needed'
}

function ReturnNote({
  banner,
  sourceId,
  brand,
}: {
  banner: ConnectBanner
  sourceId: string
  brand: string
}) {
  if (banner.connected_source === sourceId)
    return (
      <div role="status">
        <Note tone="neutral">Signed in. {brand} can now call it as you.</Note>
      </div>
    )
  if (!banner.connect_error) return null
  const action = banner.connect_error_admin_fix_source
    ? {
        label: 'Register the OAuth client',
        href: `/admin/mcp-sources/${encodeURIComponent(banner.connect_error_admin_fix_source)}`,
        variant: 'primary' as const,
      }
    : banner.retry_source
      ? {
          label: 'Try again',
          href: authorizeHref(banner.retry_source, 'library'),
          variant: 'primary' as const,
        }
      : undefined
  return (
    <div role="alert">
      <Note tone="warn" action={action}>
        Sign-in failed: {banner.connect_error}.
      </Note>
    </div>
  )
}

export function ConnectionSignInSection({
  entry,
  api,
  brand,
  isAdmin,
  arrival,
}: {
  entry: Entry
  api: ApiClient
  brand: string
  isAdmin: boolean
  arrival: ConnectReturn
}) {
  const client = useMemo(() => myConnectionsApi(api), [api])
  const queryClient = useQueryClient()
  const params =
    arrival.connected === entry.id || (arrival.connect_error && arrival.retry === entry.id)
      ? arrival
      : {}
  const list = useQuery({
    queryKey: [...MY_CONNECTIONS, params],
    queryFn: () => client.list(params),
  })
  const source = list.data?.sources.find((s) => s.id === entry.id)
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: MY_CONNECTIONS }),
      queryClient.invalidateQueries({ queryKey: KEYS.all }),
    ])

  const oauth = source?.auth_kind === 'oauth'
  return (
    <SidePanelSection
      title="Your sign-in"
      description={
        source
          ? oauth
            ? `Uses your own account. ${brand} calls this connection as you.`
            : `Uses your personal token. ${brand} calls this connection as you.`
          : undefined
      }
      end={source && <SignInStatus state={signInState(source)} />}
    >
      {list.isPending ? (
        <StateView state="loading" message="Loading…" />
      ) : list.isError ? (
        <StateView state="failed" message={'Failed to load: ' + failureText(list.error)} />
      ) : !source ? (
        <StateView
          state="nothing_found"
          message="This connection isn't available to you. Ask an admin for access."
        />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-3">
          <ReturnNote banner={list.data.banner} sourceId={entry.id} brand={brand} />
          <ConnectionSignIn
            source={source}
            brand={brand}
            isAdmin={isAdmin}
            client={client}
            onChanged={refresh}
            origin="library"
          />
          {!oauth && source.can_act && (
            <p className="tw:text-xs tw:text-muted-foreground">
              Your token is encrypted and used only for your own requests. Admins can&apos;t see it.
            </p>
          )}
        </div>
      )}
    </SidePanelSection>
  )
}
