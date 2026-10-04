import { useMutation, useQuery } from '@tanstack/react-query'
import type { AccessApi, AccessView, FinanceAccess } from '../api/access'
import { exposureApi, exposureKeys } from '../api/exposure'
import { errorText } from '../format'
import { useWalletApi } from '../shell/useWalletOverview'
import { ContainmentDialog, agentLabel } from '../ui'
import { accessName, buyingAgent } from './model'

export interface RevokeAccessProps {
  client: AccessApi
  access: FinanceAccess
  onCancel: () => void
  onDone: (view: AccessView) => Promise<void>
}

export function RevokeAccess({ client, access, onCancel, onDone }: RevokeAccessProps) {
  const api = useWalletApi()
  const exposure = useQuery({
    queryKey: exposureKeys.get('user', access.funding_user_id),
    queryFn: () => exposureApi(api).get('user', access.funding_user_id),
  })
  const revoke = useMutation({
    mutationFn: (reason: string) => client.revokeAccess(access.access_id, reason),
    onSuccess: (view) => onDone(view),
  })
  return (
    <ContainmentDialog
      open
      control="revoke_access"
      scopeLabel={`${agentLabel(buyingAgent(access))} and everyone it shares the ${accessName(access)} with`}
      exposure={exposure.data}
      exposureError={exposure.isError ? errorText(exposure.error) : null}
      reasonRequired
      busy={revoke.isPending}
      error={revoke.isError ? errorText(revoke.error) : null}
      onCancel={onCancel}
      onConfirm={(reason) => revoke.mutate(reason)}
    />
  )
}
