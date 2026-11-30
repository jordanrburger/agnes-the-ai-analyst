import { Button, FormGroup, Label } from '@keboola/design'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { personLabel } from '../../patterns/personLabel'
import { OwnerPicker, type OwnerChoice } from '../owner-picker/OwnerPicker'
import type { CertifiedQueriesClient } from './api'
import type { CertifiedQueryDetail } from './types'
import { humanError } from '../../api/errorMessages'

export interface OwnerAdminProps {
  api: ApiClient
  client: CertifiedQueriesClient
  row: CertifiedQueryDetail
  onChanged: () => Promise<unknown> | void
  toast: (message: string, kind?: 'success' | 'error') => void
}

export function OwnerAdmin({ api, client, row, onChanged, toast }: OwnerAdminProps) {
  const [owner, setOwner] = useState<OwnerChoice | null>(null)
  const [busy, setBusy] = useState(false)
  const current = row.owner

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
        <Label htmlFor="cq-owner">
          {current ? (
            <span title={current.email ? undefined : current.user_id}>
              Owner: {personLabel({ id: current.user_id, email: current.email })}
            </span>
          ) : (
            'Owner (none assigned)'
          )}
        </Label>
        <OwnerPicker api={api} id="cq-owner" value={owner} disabled={busy} onChange={setOwner} />
      </FormGroup>
      <div className="tw:flex tw:gap-2">
        <Button
          type="button"
          size="small"
          disabled={busy}
          disabledReason={owner === null ? 'Pick an owner.' : undefined}
          onClick={() =>
            owner && void run(() => client.assignOwner(row.id, owner.id), 'Owner assigned.')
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
