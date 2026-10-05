import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useAppToast } from '../../../components/Toaster'
import { IndexPage } from '../../../patterns'
import { handoff } from '../../__root'
import { studioApi } from '../../../features/studio/api'
import { DOMAIN_COLUMNS, domainCard } from '../../../features/studio/columns'
import type { StudioDomain } from '../../../features/studio/types'

export const Route = createFileRoute('/admin/studio/')({
  component: StudioIndexRoute,
})

function StudioIndexRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => studioApi(api), [api])
  const toast = useAppToast()

  const domains = useQuery({ queryKey: ['studio-domains'], queryFn: client.listDomains })

  useEffect(() => {
    if (domains.error) toast('Failed to load: ' + domains.error.message, 'error')
  }, [domains.error, toast])

  return (
    <IndexPage
      header={{
        eyebrow: `${bootstrap.instance.brand || 'Agnes'} Studio`,
        title: 'Studio',
        subtitle:
          'Chat-assisted builders for data packages, connections, and content — describe ' +
          'what you need and the assistant grounds it in your live instance.',
      }}
      notice={
        bootstrap.user.is_admin ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Admin: review pending suggestions in the{' '}
            <a href="/admin/studio/suggestions">moderation queue</a>.
          </p>
        ) : undefined
      }
      cards={{
        card: domainCard,
        storageKey: 'studio-index',
        defaultView: 'cards',
        switchable: false,
      }}
      query={{
        data: domains.data,
        isPending: domains.isPending,
        isError: domains.isError,
        error: domains.error,
      }}
      body={{
        columns: DOMAIN_COLUMNS,
        rowKey: (d: StudioDomain) => d.slug,
        onRowActivate: (d: StudioDomain) => handoff.go(`/admin/studio/${d.slug}`),
        messages: {
          loading: 'Loading…',
          empty: 'No authoring domains available.',
          failed: domains.error ? 'Failed to load: ' + domains.error.message : undefined,
        },
      }}
    />
  )
}
