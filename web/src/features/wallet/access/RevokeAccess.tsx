import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { ConfirmAction } from '../../../patterns'
import type { AccessApi, AccessView, FinanceAccess } from '../api/access'
import { errorText } from '../format'
import { ReasonField, StopsAndContinues, agentLabel, reasonIsValid } from '../ui'
import { AtStake } from './AtStake'
import { accessName, buyingAgent } from './model'
import { useBrand } from '../../../brand'

const CONTINUES = [
  'Other purchased access and new purchases keep working',
  'Its purchases stay in the records',
]

export interface RevokeAccessProps {
  client: AccessApi
  access: FinanceAccess
  onCancel: () => void
  onDone: (view: AccessView) => Promise<void>
}

export function RevokeAccess({ client, access, onCancel, onDone }: RevokeAccessProps) {
  const brand = useBrand()
  const [reason, setReason] = useState('')
  const revoke = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: (text: string) => client.revokeAccess(access.access_id, text),
    onSuccess: (view) => onDone(view),
  })
  const name = accessName(access)
  const agent = agentLabel(buyingAgent(access))
  return (
    <ConfirmAction
      open
      title="Revoke purchased access"
      body={`${name} bought by ${agent}`}
      confirmLabel="Revoke access"
      busy={revoke.isPending}
      confirmDisabled={!reasonIsValid(reason)}
      onCancel={onCancel}
      onConfirm={() => revoke.mutate(reason.trim())}
    >
      <StopsAndContinues
        stops={`Every call to the ${name} through ${brand.full} is refused, for ${agent} and everyone it is shared with. No sharing change or renewal undoes it.`}
        continues={CONTINUES}
      />
      <AtStake access={access} />
      <ReasonField value={reason} required onChange={setReason} />
      {revoke.isError && <p role="alert">{errorText(revoke.error)}</p>}
    </ConfirmAction>
  )
}
