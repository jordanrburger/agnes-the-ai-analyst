import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { toast } from '../../patterns/toast'
import { APP_TRANSFER_KEYS, appTransferApi, invalidateAppTransfer } from './appApi'
import { personName } from './api'
import { AppTransferDialog } from './AppTransferDialog'
import { transferError } from './errors'

export interface AppTransferControlProps {
  api: ApiClient
  slug: string
  ownerId: string | null | undefined
  ownerIdentity: boolean
}

export function AppTransferControl({ api, slug, ownerId, ownerIdentity }: AppTransferControlProps) {
  const queryClient = useQueryClient()
  const client = useMemo(() => appTransferApi(api), [api])
  const [open, setOpen] = useState(false)
  const offer = useQuery({
    queryKey: APP_TRANSFER_KEYS.app(slug),
    queryFn: () => client.forApp(slug),
  })
  const cancel = useMutation({
    mutationFn: (offerId: string) => client.cancel(offerId),
    meta: { errorShownInline: true },
    onSuccess: () => {
      toast.success('Offer cancelled')
      invalidateAppTransfer(queryClient, slug)
    },
    onError: () => invalidateAppTransfer(queryClient, slug),
  })
  const pending = offer.data?.status === 'pending' ? offer.data : null
  if (pending) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-2">
        <Note
          tone="neutral"
          role="status"
          action={{
            label: cancel.isPending ? 'Cancelling…' : 'Cancel offer',
            onClick: () => {
              if (!cancel.isPending) cancel.mutate(pending.id)
            },
          }}
        >
          Waiting for {personName(pending.to_user)} to accept. Nothing changes until they do.
        </Note>
        {cancel.error && (
          <Note tone="danger" role="alert">
            Could not cancel the offer: {transferError(cancel.error)}
          </Note>
        )}
      </div>
    )
  }
  return (
    <div>
      <Button variant="secondary" size="small" onClick={() => setOpen(true)}>
        Hand over this app…
      </Button>
      <AppTransferDialog
        api={api}
        slug={slug}
        ownerId={ownerId}
        ownerIdentity={ownerIdentity}
        open={open}
        onClose={() => setOpen(false)}
      />
    </div>
  )
}
