import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, Note } from '../../patterns'
import { APP_TRANSFER_KEYS, appTransferApi, invalidateAppTransfer, type AppOffer } from './appApi'
import { personName } from './api'
import { isClosed, transferError } from './errors'

export function acceptedText(offer: AppOffer): string {
  const name = offer.app_name ?? 'the app'
  if (offer.redeployed) return `You now own ${name}. It was redeployed for you.`
  if (offer.redeploy_required)
    return `You now own ${name}. It needs a redeploy before it runs again: deploy it, or ask someone who may.`
  return `You now own ${name}.`
}

export function AppOfferBanners({ api }: { api: ApiClient }) {
  const queryClient = useQueryClient()
  const client = useMemo(() => appTransferApi(api), [api])
  const [asking, setAsking] = useState<AppOffer | null>(null)
  const [settled, setSettled] = useState<string[]>([])
  const incoming = useQuery({
    queryKey: APP_TRANSFER_KEYS.incoming,
    queryFn: () => client.incoming(),
    retry: false,
  })
  const decide = useMutation<
    AppOffer,
    Error,
    { offer: AppOffer; decision: 'accept' | 'decline'; confirmed: boolean }
  >({
    meta: { errorShownInline: true, success: { inPlace: true } },
    mutationFn: ({ offer, decision, confirmed }) =>
      decision === 'accept' ? client.accept(offer.id, confirmed) : client.decline(offer.id),
    onSuccess: (result, { decision }) => {
      setAsking(null)
      setSettled((prev) => [
        ...prev,
        decision === 'accept' ? acceptedText(result) : 'You declined the offer. The owner is told.',
      ])
      invalidateAppTransfer(queryClient, result.app_slug)
    },
    onError: (error) => {
      if (isClosed(error)) invalidateAppTransfer(queryClient)
    },
  })
  const offers = (incoming.data ?? []).filter((offer) => offer.status === 'pending')
  const act = (offer: AppOffer, decision: 'accept' | 'decline') => {
    if (decide.isPending) return
    if (decision === 'accept' && offer.owner_data_access) {
      decide.reset()
      setAsking(offer)
      return
    }
    decide.mutate({ offer, decision, confirmed: false })
  }
  const label = (offer: AppOffer, decision: 'accept' | 'decline') =>
    decide.isPending &&
    decide.variables?.offer.id === offer.id &&
    decide.variables.decision === decision
      ? decision === 'accept'
        ? 'Accepting…'
        : 'Declining…'
      : decision === 'accept'
        ? 'Accept'
        : 'Decline'
  return (
    <>
      {settled.map((text) => (
        <Note key={text} tone="neutral" role="status">
          {text}
        </Note>
      ))}
      {offers.map((offer) => (
        <Note
          key={offer.id}
          tone="neutral"
          role="status"
          heading={`${personName(offer.from_user)} offers you ownership of ${offer.app_name ?? 'an app'}`}
          actions={[
            { label: label(offer, 'accept'), onClick: () => act(offer, 'accept') },
            { label: label(offer, 'decline'), onClick: () => act(offer, 'decline') },
          ]}
        >
          {offer.message ? (
            <span className="tw:whitespace-pre-wrap">{`“${offer.message}” `}</span>
          ) : null}
          Nothing changes until you accept. The app’s old credentials stop working and it is
          redeployed for you if you may deploy apps.
        </Note>
      ))}
      {decide.error && !asking && (
        <Note tone="danger" role="alert">
          {transferError(decide.error)}
        </Note>
      )}
      <ConfirmAction
        open={asking !== null}
        title="Take over this app"
        body={asking?.owner_data_access_warning ?? undefined}
        confirmLabel="Accept and take over"
        busyLabel="Accepting…"
        tone="primary"
        busy={decide.isPending}
        error={decide.error ? transferError(decide.error) : undefined}
        onCancel={() => setAsking(null)}
        onConfirm={() => {
          if (asking) decide.mutate({ offer: asking, decision: 'accept', confirmed: true })
        }}
      />
    </>
  )
}
