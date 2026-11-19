import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import type { PersonOption } from '../../patterns/PersonPicker'
import {
  invalidateTransfer,
  ownershipTransferApi,
  personName,
  type OwnershipOffer,
} from '../ownership-transfer/api'
import { transferError } from '../ownership-transfer/errors'
import { TransferDialog } from '../ownership-transfer/TransferDialog'
import type { ShareOwnership } from './ShareDialog'

export interface ShareOwnershipInput {
  api: ApiClient
  artifactId: string
  me: string | null | undefined
  ownerId: string | null | undefined
  offer: OwnershipOffer | null | undefined
  canOffer: boolean
  brand: string
}

function useShareOwnership({
  api,
  artifactId,
  me,
  ownerId,
  offer,
  canOffer,
  brand,
}: ShareOwnershipInput): { ownership: ShareOwnership; dialog: ReactNode } {
  const queryClient = useQueryClient()
  const client = useMemo(() => ownershipTransferApi(api), [api])
  const [target, setTarget] = useState<PersonOption | null>(null)
  const cancel = useMutation({
    mutationFn: (transferId: string) => client.cancel(transferId),
    meta: { errorShownInline: true },
    onSuccess: () => {
      toast.success('Offer cancelled')
      invalidateTransfer(queryClient, artifactId)
    },
    onError: (error) => {
      toast.error(`Could not cancel the offer: ${transferError(error)}`)
      invalidateTransfer(queryClient, artifactId)
    },
  })
  const waiting = offer?.status === 'pending' ? offer : null
  const mine = Boolean(waiting && me && waiting.from_user.id === me)
  const ownership: ShareOwnership = {
    offeredTo: waiting?.to_user.id ?? null,
    offeredName: waiting ? personName(waiting.to_user) : undefined,
    cancelling: cancel.isPending,
    onCancel:
      waiting && mine
        ? () => {
            if (!cancel.isPending) cancel.mutate(waiting.id)
          }
        : undefined,
    onMakeOwner:
      canOffer && !waiting
        ? (person) => setTarget({ id: person.id, email: person.email, name: person.name })
        : undefined,
  }
  const dialog = target ? (
    <TransferDialog
      key={target.id}
      api={api}
      artifactId={artifactId}
      ownerId={ownerId}
      open
      initialPerson={target}
      onClose={() => setTarget(null)}
      facts={{ brand }}
    />
  ) : null
  return { ownership, dialog }
}

export function WithShareOwnership({
  children,
  ...input
}: ShareOwnershipInput & { children: (ownership: ShareOwnership) => ReactNode }) {
  const { ownership, dialog } = useShareOwnership(input)
  return (
    <>
      {children(ownership)}
      {dialog}
    </>
  )
}
