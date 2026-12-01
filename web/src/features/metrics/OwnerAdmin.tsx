import { Button, FormGroup, Label } from '@keboola/design'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { personLabel } from '../../patterns/personLabel'
import { OwnerPicker, type OwnerChoice } from '../owner-picker/OwnerPicker'
import type { metricsApi } from './api'
import type { ApprovalBlock } from './types'
import { humanError } from '../../api/errorMessages'

type Client = ReturnType<typeof metricsApi>

export interface OwnerAdminProps {
  api: ApiClient
  client: Client
  metricId: string
  approval: ApprovalBlock
  onChanged: () => Promise<unknown> | void
  toast: (message: string, kind?: 'success' | 'error') => void
}

export function OwnerAdmin({ api, client, metricId, approval, onChanged, toast }: OwnerAdminProps) {
  const [owner, setOwner] = useState<OwnerChoice | null>(null)
  const [busy, setBusy] = useState(false)
  const current = approval.owner

  const run = async (action: () => Promise<unknown>, done: string) => {
    setBusy(true)
    try {
      await action()
      setOwner(null)
      toast(done, 'success')
      await onChanged()
    } catch (error) {
      toast(error instanceof Error ? humanError(error) : 'Saving failed.', 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="tw:flex tw:flex-col tw:gap-2" aria-label="Owner">
      <h3>Owner</h3>
      <FormGroup>
        <Label htmlFor="ma-owner">
          {current ? (
            <span title={current.email ? undefined : current.user_id}>
              Owner: {personLabel({ id: current.user_id, email: current.email })}
            </span>
          ) : (
            'Owner (none assigned)'
          )}
        </Label>
        <OwnerPicker api={api} id="ma-owner" value={owner} disabled={busy} onChange={setOwner} />
      </FormGroup>
      <div className="tw:flex tw:gap-2">
        <Button
          type="button"
          size="small"
          disabled={busy}
          disabledReason={owner === null ? 'Pick an owner.' : undefined}
          onClick={() =>
            owner && void run(() => client.assignOwner(metricId, owner.id), 'Owner assigned.')
          }
        >
          Assign
        </Button>
        {current && (
          <Button
            type="button"
            size="small"
            variant="secondary"
            disabled={busy}
            onClick={() => void run(() => client.removeOwner(metricId), 'Owner removed.')}
          >
            Remove
          </Button>
        )}
      </div>
      <Note tone="neutral">Changing or removing the owner keeps the existing approvals.</Note>
    </section>
  )
}
