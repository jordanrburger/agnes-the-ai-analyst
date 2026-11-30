import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { AppLink, ChatCard, ChatCardActions, ChatCardHead } from '../../patterns'
import {
  packageAccessCardKey,
  tablesParam,
  type PackageAccessCard,
  type PackageAccessClient,
  type RestrictedTable,
} from './api'
import { RequestAccessDialog } from './RequestAccessDialog'
import { RequestStateLine } from './RequestStateLine'

const packagePath = (slug: string) => `/catalog/p/${encodeURIComponent(slug)}`

export function PackageAccessOfferCard({
  card,
  client,
}: {
  card: PackageAccessCard
  client: PackageAccessClient
}) {
  const queryClient = useQueryClient()
  const ids = tablesParam(card.tables.map((t) => t.id))
  const key = packageAccessCardKey(card.package.slug, ids)
  const live = useQuery({
    queryKey: key,
    queryFn: () => client.card(card.package.slug, ids),
    initialData: card,
    initialDataUpdatedAt: 0,
    retry: false,
  })
  const [open, setOpen] = useState(false)
  const current = live.data
  const requestable: RestrictedTable[] = current.tables
    .filter((t) => !t.request || t.request.status === 'declined')
    .map((t) => ({ id: t.id, name: t.name, state: t.state }))

  if (current.kind === 'nothing_restricted') return null
  const destination = current.destination === 'off' ? null : current.destination

  return (
    <ChatCard label={`Restricted tables: ${current.package.name}`}>
      <ChatCardHead
        title="Restricted for you"
        sub={`${current.package.name} · ${current.tables.map((t) => t.name).join(', ')}`}
      />
      {current.tables.map((t) =>
        t.request ? (
          <div key={t.id} className="tw:flex tw:flex-wrap tw:gap-x-2 tw:text-sm">
            <span className="tw:font-medium">{t.name}</span>
            <RequestStateLine request={t.request} />
          </div>
        ) : null,
      )}
      <ChatCardActions>
        {destination && requestable.length > 0 ? (
          <Button variant="primary" size="small" onClick={() => setOpen(true)}>
            Request access
          </Button>
        ) : null}
        <AppLink href={packagePath(current.package.slug)} className="tw:text-sm">
          Open the package page
        </AppLink>
      </ChatCardActions>
      {open && destination ? (
        <RequestAccessDialog
          slug={current.package.slug}
          packageName={current.package.name}
          destination={destination}
          tables={requestable}
          preselected={requestable.map((t) => t.id)}
          client={client}
          onRequested={() => void queryClient.invalidateQueries({ queryKey: key })}
          onClose={() => setOpen(false)}
        />
      ) : null}
    </ChatCard>
  )
}
