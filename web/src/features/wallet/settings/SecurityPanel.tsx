import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useState } from 'react'
import { ConfirmAction, FactList, type QueryLike } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import type { ControlsApi } from '../api/controls'
import { overviewKeys, type WalletOverview } from '../api/overview'
import { OverviewState } from '../overview/OverviewPanel'
import { StatusBadge } from '../shell/StatusBadge'
import type { Toast } from '../shell/toast'

const FREEZE_EFFECT =
  'While the wallet is frozen, every new Wallet Purchase is refused for every user and agent. Purchases already signed still settle on chain. You can unfreeze at any time.'

const UNFREEZE_EFFECT =
  'Agents can make Wallet Purchases again, within each user allowance and mandate.'

export function SecurityPanel({
  client,
  overview,
  toast,
}: {
  client: ControlsApi
  overview: QueryLike<WalletOverview>
  toast: Toast
}) {
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const frozen = overview.data?.status === 'frozen'

  const transition = useMutation({
    mutationFn: () => (frozen ? client.unfreeze() : client.freeze()),
    onSuccess: (state) => {
      toast(state.status === 'frozen' ? 'Wallet frozen' : 'Wallet unfrozen', 'success')
      setConfirming(false)
      return queryClient.invalidateQueries({ queryKey: overviewKeys.all })
    },
    onError: (e: Error) => setError(e.message),
  })

  const close = useCallback(() => setConfirming(false), [])

  if (!overview.data) return <OverviewState overview={overview} />

  return (
    <>
      <SectionCard
        id="wallet-security"
        title="Freeze the wallet"
        actions={
          <Button
            type="button"
            variant={frozen ? 'primary' : 'danger'}
            onClick={() => {
              setError(null)
              setConfirming(true)
            }}
          >
            {frozen ? 'Unfreeze wallet' : 'Freeze wallet'}
          </Button>
        }
      >
        <FactList
          facts={[{ label: 'Status', value: <StatusBadge value={overview.data.status} /> }]}
        />
        <p>{frozen ? UNFREEZE_EFFECT : FREEZE_EFFECT}</p>
      </SectionCard>
      <ConfirmAction
        open={confirming}
        title={frozen ? 'Unfreeze the Agent Wallet?' : 'Freeze the Agent Wallet?'}
        body={
          <>
            {frozen ? UNFREEZE_EFFECT : FREEZE_EFFECT}
            {error && (
              <span role="alert" className="tw:mt-2 tw:block tw:text-destructive">
                {error}
              </span>
            )}
          </>
        }
        confirmLabel={frozen ? 'Unfreeze' : 'Freeze'}
        busyLabel={frozen ? 'Unfreezing…' : 'Freezing…'}
        busy={transition.isPending}
        tone={frozen ? 'primary' : 'danger'}
        onCancel={close}
        onConfirm={() => {
          setError(null)
          transition.mutate()
        }}
      />
    </>
  )
}
