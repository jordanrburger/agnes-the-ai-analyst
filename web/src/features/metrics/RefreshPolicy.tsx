import { Checkbox } from '@keboola/design'
import { useState } from 'react'
import type { metricsApi, PolicyChange } from './api'
import type { ApprovalBlock } from './types'
import { humanError } from '../../api/errorMessages'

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
  const filterable = approval.filterable_dimensions ?? []
  const timeRange = approval.reader_time_range === true
  const dimensions = (approval.contract?.dimensions as string[] | undefined) ?? []

  if (!canManage) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-1">
        <p>
          {enabled
            ? 'Reports refresh this metric when a reader opens them.'
            : 'Reports do not refresh this metric when a reader opens them.'}
        </p>
        <p>
          {filterable.length > 0
            ? `Readers may filter reports by: ${filterable.join(', ')}.`
            : 'Readers may not filter reports that use this metric.'}
        </p>
      </div>
    )
  }

  const change = async (next: PolicyChange, message: string) => {
    setBusy(true)
    try {
      await client.setPolicy(metricId, next)
      toast(message, 'success')
      await onChanged()
    } catch (error) {
      toast(error instanceof Error ? humanError(error) : 'Saving failed.', 'error')
    } finally {
      setBusy(false)
    }
  }

  const toggleDimension = (name: string, on: boolean) =>
    change(
      { filterable_dimensions: on ? [...filterable, name] : filterable.filter((d) => d !== name) },
      on ? `Readers may filter by ${name}.` : `Readers may no longer filter by ${name}.`,
    )

  return (
    <section className="tw:flex tw:flex-col tw:gap-2" aria-label="Refresh policy">
      <h3>Refresh policy</h3>
      <Checkbox
        checked={enabled}
        disabled={busy}
        onCheckedChange={(on) =>
          void change(
            { refresh_on_open: on === true },
            on === true ? 'Refresh on open is on.' : 'Refresh on open is off.',
          )
        }
      >
        Refresh when a reader opens a report
      </Checkbox>
      <h3>Reader filters</h3>
      {dimensions.length === 0 ? (
        <p>Approve this metric with dimensions to let readers filter by them.</p>
      ) : (
        dimensions.map((name) => (
          <Checkbox
            key={name}
            checked={filterable.includes(name)}
            disabled={busy}
            onCheckedChange={(on) => void toggleDimension(name, on === true)}
          >
            Readers may filter by {name}
          </Checkbox>
        ))
      )}
      <Checkbox
        checked={timeRange}
        disabled={busy}
        onCheckedChange={(on) =>
          void change(
            { reader_time_range: on === true },
            on === true
              ? 'Readers may narrow the time range.'
              : 'Readers may no longer narrow the time range.',
          )
        }
      >
        Readers may narrow the time range
      </Checkbox>
    </section>
  )
}
