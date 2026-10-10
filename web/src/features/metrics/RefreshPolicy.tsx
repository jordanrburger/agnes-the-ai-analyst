import { Checkbox } from '@keboola/design'
import { useState } from 'react'
import type { metricsApi } from './api'
import type { ApprovalBlock } from './types'

type Client = ReturnType<typeof metricsApi>

export interface RefreshPolicyProps {
  client: Client
  metricId: string
  approval: ApprovalBlock
  canManage: boolean
  onChanged: () => Promise<unknown> | void
  toast: (message: string, kind?: 'success' | 'error') => void
}

export function RefreshPolicy({
  client,
  metricId,
  approval,
  canManage,
  onChanged,
  toast,
}: RefreshPolicyProps) {
  const [busy, setBusy] = useState(false)
  const enabled = approval.refresh_on_open === true

  if (!canManage) {
    return (
      <p>
        {enabled
          ? 'Reports refresh this metric when a reader opens them.'
          : 'Reports do not refresh this metric when a reader opens them.'}
      </p>
    )
  }

  const change = async (next: boolean) => {
    setBusy(true)
    try {
      await client.setPolicy(metricId, next)
      toast(next ? 'Refresh on open is on.' : 'Refresh on open is off.', 'success')
      await onChanged()
    } catch (error) {
      toast(error instanceof Error ? error.message : 'Saving failed.', 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="tw:flex tw:flex-col tw:gap-2" aria-label="Refresh policy">
      <h3>Refresh policy</h3>
      <Checkbox
        checked={enabled}
        disabled={busy}
        onCheckedChange={(on) => void change(on === true)}
      >
        Refresh when a reader opens a report
      </Checkbox>
    </section>
  )
}
