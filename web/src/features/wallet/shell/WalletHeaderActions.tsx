import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import { allowancesKeys } from '../api/allowances'
import { controlsApi, type WalletControlResult } from '../api/controls'
import { exposureApi, exposureKeys } from '../api/exposure'
import { mandatesKeys } from '../api/mandates'
import { merchantsKeys } from '../api/merchants'
import { overviewKeys, type WalletOverview } from '../api/overview'
import { errorText } from '../format'
import { ContainmentDialog } from '../ui'
import { ControlResultDialog, walletControlState } from './ControlResultDialog'
import { networkLabel } from './network'
import { useWalletApi } from './useWalletOverview'

export function useWalletExposure(enabled: boolean) {
  const api = useWalletApi()
  const client = useMemo(() => exposureApi(api), [api])
  return useQuery({
    queryKey: exposureKeys.get('wallet'),
    queryFn: () => client.get('wallet'),
    enabled,
  })
}

export function useInvalidateWallet() {
  const queryClient = useQueryClient()
  return useCallback(
    () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: overviewKeys.all }),
        queryClient.invalidateQueries({ queryKey: exposureKeys.all }),
        queryClient.invalidateQueries({ queryKey: mandatesKeys.all }),
        queryClient.invalidateQueries({ queryKey: allowancesKeys.all }),
        queryClient.invalidateQueries({ queryKey: merchantsKeys.all }),
      ]),
    [queryClient],
  )
}

export function WalletHeaderActions({ overview }: { overview: WalletOverview | undefined }) {
  const api = useWalletApi()
  const client = useMemo(() => controlsApi(api), [api])
  const invalidate = useInvalidateWallet()
  const [open, setOpen] = useState(false)
  const [result, setResult] = useState<WalletControlResult | null>(null)
  const frozen = overview?.status === 'frozen'
  const exposure = useWalletExposure(open)
  const transition = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: (reason: string) => (frozen ? client.unfreeze(reason) : client.freeze(reason)),
    onSuccess: (data) => {
      setOpen(false)
      setResult(data)
      return invalidate()
    },
  })
  const cancel = useCallback(() => {
    setOpen(false)
    transition.reset()
  }, [transition])
  const closeResult = useCallback(() => setResult(null), [])

  if (!overview?.can_control) return null
  if (overview.status !== 'active' && overview.status !== 'frozen') return null
  return (
    <>
      <Button
        type="button"
        variant={frozen ? 'primary' : 'danger'}
        onClick={() => {
          transition.reset()
          setOpen(true)
        }}
      >
        {frozen ? 'Unfreeze wallet' : 'Freeze wallet'}
      </Button>
      {open && (
        <ContainmentDialog
          open
          control={frozen ? 'unfreeze_wallet' : 'freeze_wallet'}
          scopeLabel={`The Agent Wallet on ${networkLabel(overview.network)}`}
          exposure={exposure.data}
          exposureError={exposure.isError ? errorText(exposure.error) : null}
          reasonRequired={!frozen}
          busy={transition.isPending}
          error={transition.isError ? errorText(transition.error) : null}
          onCancel={cancel}
          onConfirm={(reason) => transition.mutate(reason)}
        />
      )}
      {result && (
        <ControlResultDialog
          title={result.after.status === 'frozen' ? 'Wallet frozen' : 'Wallet unfrozen'}
          before={walletControlState(result.before)}
          after={walletControlState(result.after)}
          exposureBefore={result.exposure_before}
          exposure={result.exposure}
          afterIsCurrent={result.after_is_current}
          onClose={closeResult}
        />
      )}
    </>
  )
}
