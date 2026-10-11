import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useState } from 'react'
import { Note } from '../../patterns'
import type { metricsApi } from './api'
import type { ApprovalBlock } from './types'

type Client = ReturnType<typeof metricsApi>

export interface OwnerAdminProps {
  client: Client
  metricId: string
  approval: ApprovalBlock
  onChanged: () => Promise<unknown> | void
  toast: (message: string, kind?: 'success' | 'error') => void
}

export function OwnerAdmin({ client, metricId, approval, onChanged, toast }: OwnerAdminProps) {
  const [owner, setOwner] = useState('')
  const [busy, setBusy] = useState(false)
  const current = approval.owner

  const run = async (action: () => Promise<unknown>, done: string) => {
    setBusy(true)
    try {
      await action()
      setOwner('')
      toast(done, 'success')
      await onChanged()
    } catch (error) {
      toast(error instanceof Error ? error.message : 'Saving failed.', 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="tw:flex tw:flex-col tw:gap-2" aria-label="Owner">
      <h3>Owner</h3>
      <FormGroup>
        <Label htmlFor="ma-owner">
          {current ? `Owner: ${current.email ?? current.user_id}` : 'Owner (none assigned)'}
        </Label>
        <TextInput
          id="ma-owner"
          type="email"
          placeholder="owner@example.com"
          value={owner}
          disabled={busy}
          onValueChange={setOwner}
        />
      </FormGroup>
      <div className="tw:flex tw:gap-2">
        <Button
          type="button"
          size="small"
          disabled={busy || owner.trim() === ''}
          onClick={() =>
            void run(() => client.assignOwner(metricId, owner.trim()), 'Owner assigned.')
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
