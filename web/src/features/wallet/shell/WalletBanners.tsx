import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import { Note } from '../../../patterns'
import { controlsApi } from '../api/controls'
import { overviewKeys, type WalletOverview } from '../api/overview'
import type { Toast } from './toast'
import { useWalletApi } from './useWalletOverview'

export function WalletBanners({
  overview,
  toast,
}: {
  overview: WalletOverview | undefined
  toast: Toast
}) {
  const api = useWalletApi()
  const client = useMemo(() => controlsApi(api), [api])
  const queryClient = useQueryClient()
  const resume = useMutation({
    mutationFn: client.resumeScan,
    onSuccess: () => {
      toast('Reconciliation resumed', 'success')
      return queryClient.invalidateQueries({ queryKey: overviewKeys.all })
    },
    onError: (e: Error) => toast('Resume failed: ' + e.message, 'error'),
  })
  if (!overview?.scan_halted_reason) return null
  return (
    <Note tone="warn">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3" role="status">
        <span>
          Reconciliation is halted: {overview.scan_halted_reason}. New Wallet Purchases are refused
          until someone checks the chain and resumes the scan.
        </span>
        <Button
          type="button"
          size="small"
          variant="primary"
          disabled={resume.isPending}
          onClick={() => resume.mutate()}
        >
          {resume.isPending ? 'Resuming…' : 'Resume scan'}
        </Button>
      </div>
    </Note>
  )
}
