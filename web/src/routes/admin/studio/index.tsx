import { AppLink } from '../../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { toast } from '../../../patterns/toast'
import { IndexPage } from '../../../patterns'
import { handoff } from '../../__root'
import { studioApi } from '../../../features/studio/api'
import { DOMAIN_COLUMNS, domainCard } from '../../../features/studio/columns'
import type { StudioDomain } from '../../../features/studio/types'
import { humanError } from '../../../api/errorMessages'
import { useUrlSearchTerm } from '../../../patterns/listState'
import { brandNames } from '../../../brand'

export const Route = createFileRoute('/admin/studio/')({
  component: StudioIndexRoute,
})

function StudioIndexRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => studioApi(api), [api])
  const { term, setTerm } = useUrlSearchTerm()

  const domains = useQuery({ queryKey: ['studio-domains'], queryFn: client.listDomains })

  useEffect(() => {
    if (domains.error) toast('Failed to load: ' + humanError(domains.error), 'error')
  }, [domains.error])

  return (
    <IndexPage
      header={{
        eyebrow: `${brandNames(bootstrap.instance).full} Studio`,
        title: 'Studio',
        subtitle:
          'Chat-assisted builders for data packages, connections, and content — describe ' +
          'what you need and the assistant grounds it in your live instance.',
      }}
      notice={
        bootstrap.user.is_admin ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Admin: review pending suggestions in the{' '}
            <AppLink href="/admin/studio/suggestions">moderation queue</AppLink>.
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
      search={{
        label: 'Search domains',
        placeholder: 'Search domains…',
        value: term,
        onChange: setTerm,
        searchText: (d: StudioDomain) => [d.title, d.subtitle, d.slug],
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
