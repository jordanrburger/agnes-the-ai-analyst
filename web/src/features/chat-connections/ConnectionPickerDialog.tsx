import { Button, SearchInput } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { DialogShell, ListRow, LogoOrMonogram, StateView } from '../../patterns'
import type { ChatConnectionsClient, ConnectionCard, ConnectionOffer } from './api'
import { offerState } from './copy'
import { useBrand } from '../../brand'
import {
  offerTarget,
  offersMatching,
  serviceTarget,
  unlistedService,
  type PickTarget,
} from './pick'

const SEARCH_ID = 'chat-connection-search'

export const ConnectionPickerDialog = ({
  client,
  agentName,
  mine = false,
  session,
  onPicked,
  onClose,
}: {
  client: ChatConnectionsClient
  agentName: string
  mine?: boolean
  session: () => Promise<string>
  onPicked: (card: ConnectionCard) => void
  onClose: () => void
}) => {
  const brand = useBrand()
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const offers = useQuery({
    queryKey: ['chat-connections', 'picker'],
    queryFn: async () => client.list(await session()),
    gcTime: 0,
    retry: false,
    meta: { errorShownInline: true },
  })
  const all: readonly ConnectionOffer[] = offers.data ?? []
  const rows = offersMatching(all, query)
  const unlisted = offers.isSuccess ? unlistedService(all, query) : null

  const pick = (target: PickTarget) => {
    setBusy(true)
    setError('')
    session()
      .then((sessionId) => client.card(target, sessionId))
      .then(
        (card) => {
          setBusy(false)
          onPicked(card)
          onClose()
        },
        () => {
          setBusy(false)
          setError('That didn’t work. Try again.')
        },
      )
  }

  return (
    <DialogShell
      open
      title={mine ? 'Your connections' : 'Add a connection'}
      body={
        mine
          ? `Connect a service with your own account so ${agentName} can use it for you. The next step shows in the chat.`
          : `Pick a service for ${agentName} to work with. The next step shows in the chat.`
      }
      onDismiss={onClose}
      initialFocusId={SEARCH_ID}
      error={error}
      actions={
        <Button type="button" variant="invisible" onClick={onClose}>
          Close
        </Button>
      }
    >
      <SearchInput
        id={SEARCH_ID}
        aria-label="Find a service, or type one that isn’t listed"
        placeholder="Find a service, or type one that isn’t listed"
        value={query}
        disableDebounce
        onValueChange={setQuery}
      />
      {offers.isPending && <StateView state="loading" message="Loading services…" />}
      {offers.isError && (
        <StateView
          state="failed"
          message="The services could not be loaded."
          action={
            <Button type="button" variant="secondary" onClick={() => void offers.refetch()}>
              Try again
            </Button>
          }
        />
      )}
      {offers.isSuccess && all.length === 0 && !query.trim() && (
        <StateView state="empty" message="No services are set up yet. Type the one you need." />
      )}
      <div className="tw:flex tw:flex-col">
        {rows.map((offer) => (
          <ListRow
            key={offer.source_id}
            size="large"
            mark={
              <LogoOrMonogram name={offer.name} src={offer.logo} seed={offer.source_id} size={32} />
            }
            title={offer.name}
            sub={offerState(offer, agentName, mine)}
            disabled={
              busy || (mine && offer.state !== 'sign_in_needed' && offer.state !== 'no_access')
            }
            onClick={() => pick(offerTarget(offer))}
          />
        ))}
        {unlisted && (
          <ListRow
            size="large"
            mark={<LogoOrMonogram name={unlisted} size={32} />}
            title={unlisted}
            sub={`Not set up in ${brand.full} yet`}
            disabled={busy}
            onClick={() => pick(serviceTarget(unlisted))}
          />
        )}
      </div>
    </DialogShell>
  )
}
