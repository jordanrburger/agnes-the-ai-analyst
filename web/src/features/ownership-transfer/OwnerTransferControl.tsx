import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { toast } from '../../patterns/toast'
import { invalidateTransfer, ownershipTransferApi, personName, type OwnershipOffer } from './api'
import { transferError } from './errors'
import { TransferDialog } from './TransferDialog'

export interface OwnerTransferControlProps {
  api: ApiClient
  artifactId: string
  ownerId: string | null | undefined
  offer: OwnershipOffer | null | undefined
  canOffer: boolean
}

export function OwnerTransferControl({
  api,
  artifactId,
  ownerId,
  offer,
  canOffer,
}: OwnerTransferControlProps) {
  const queryClient = useQueryClient()
  const client = useMemo(() => ownershipTransferApi(api), [api])
  const [open, setOpen] = useState(false)
  const cancel = useMutation({
    mutationFn: (transferId: string) => client.cancel(transferId),
    meta: { errorShownInline: true },
    onSuccess: () => {
      toast.success('Offer cancelled')
      invalidateTransfer(queryClient, artifactId)
    },
    onError: () => invalidateTransfer(queryClient, artifactId),
  })
  const pending = offer?.status === 'pending' ? offer : null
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
  if (!canOffer) return null
  return (
    <div>
      <Button variant="secondary" size="small" onClick={() => setOpen(true)}>
        Offer ownership…
      </Button>
      <TransferDialog
        api={api}
        artifactId={artifactId}
        ownerId={ownerId}
        open={open}
        onClose={() => setOpen(false)}
      />
    </div>
  )
}
