import { Checkbox } from '@keboola/design'
import { useState } from 'react'
import { Note } from '../../patterns'
import type { CertifiedQueriesClient } from './api'
import type { CertifiedQueryDetail } from './types'
import { humanError } from '../../api/errorMessages'

export interface RefreshPolicyProps {
  client: CertifiedQueriesClient
  row: CertifiedQueryDetail
  onChanged: () => Promise<unknown> | void
  toast: (message: string, kind?: 'success' | 'error') => void
}

export function RefreshPolicy({ client, row, onChanged, toast }: RefreshPolicyProps) {
  const [busy, setBusy] = useState(false)
  const enabled = row.refresh_on_open === true

  if (!row.capabilities.can_manage) {
    return (
      <p>
        {enabled
          ? 'Reports refresh this query when a reader opens them.'
          : 'Reports do not refresh this query when a reader opens them.'}
      </p>
    )
  }

  const change = async (next: boolean) => {
    setBusy(true)
    try {
      await client.setRefreshOnOpen(row.id, next)
      toast(next ? 'Refresh on open is on.' : 'Refresh on open is off.', 'success')
      await onChanged()
    } catch (error) {
      toast(error instanceof Error ? humanError(error) : 'Saving failed.', 'error')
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
      <Note tone="neutral">
        Reports keep this query&apos;s numbers fresh only while its certification is current and its
        daily check is healthy. The setting does not change the certification.
      </Note>
    </section>
  )
}
