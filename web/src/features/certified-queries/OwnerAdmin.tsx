import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useState } from 'react'
import { Note } from '../../patterns'
import type { CertifiedQueriesClient } from './api'
import type { CertifiedQueryDetail } from './types'

export interface OwnerAdminProps {
  client: CertifiedQueriesClient
  row: CertifiedQueryDetail
  onChanged: () => Promise<unknown> | void
  toast: (message: string, kind?: 'success' | 'error') => void
}

export function OwnerAdmin({ client, row, onChanged, toast }: OwnerAdminProps) {
  const [owner, setOwner] = useState('')
  const [busy, setBusy] = useState(false)
  const current = row.owner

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
        <Label htmlFor="cq-owner">
          {current ? `Owner: ${current.email ?? current.user_id}` : 'Owner (none assigned)'}
        </Label>
        <TextInput
          id="cq-owner"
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
            void run(() => client.assignOwner(row.id, owner.trim()), 'Owner assigned.')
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
            onClick={() => void run(() => client.removeOwner(row.id), 'Owner removed.')}
          >
            Remove
          </Button>
        )}
      </div>
      <Note tone="neutral">
        The query is run as its owner when it is certified. Changing or removing the owner makes the
        current certification stale.
      </Note>
    </section>
  )
}
