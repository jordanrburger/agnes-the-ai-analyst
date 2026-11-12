import { FormGroup, Label } from '@keboola/design'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction } from '../../patterns'
import { OwnerPicker, type OwnerChoice } from '../owner-picker/OwnerPicker'
import { firstName, ownerLabel } from './PendingBlock'
import type { AdminAgentRow } from './types'
import { pluralWord } from '../../patterns/pluralize'

export interface TransferDialogProps {
  api: ApiClient
  row: AdminAgentRow | null
  agentName: string
  busy: boolean
  onCancel: () => void
  onConfirm: (row: AdminAgentRow, owner: OwnerChoice) => void
}

export function canTransfer(row: AdminAgentRow): boolean {
  return !row.is_default && row.owner_state !== 'system'
}

function consequences(row: AdminAgentRow, next: string): string[] {
  const lines = ['It keeps its setup and schedules. Its memories and run history move with it.']
  if (row.shares.length > 0) {
    lines.push(
      `The groups it's shared with keep it. From now on it reaches data through ${next}'s access, so they may see more or less than before.`,
    )
  }
  if (row.live_tokens > 0) {
    lines.push(
      `Its ${row.live_tokens} live agent ${pluralWord(row.live_tokens, 'token')} ${pluralWord(row.live_tokens, 'stops', 'stop')} working. ${next} can make new ones.`,
    )
  }
  lines.push(`If a connection signs in as the owner, it uses ${next}'s sign-in from now on.`)
  lines.push(`Webhooks the previous owner set up are removed. ${next} can add new ones.`)
  lines.push(`${next} gets a note in their Inbox.`)
  return lines
}

export function TransferDialog({
  api,
  row,
  agentName,
  busy,
  onCancel,
  onConfirm,
}: TransferDialogProps) {
  const [owner, setOwner] = useState<OwnerChoice | null>(null)
  useEffect(() => setOwner(null), [row?.id])
  const same = owner !== null && row !== null && owner.id === row.owner_id
  const next = owner ? firstName(owner.label) : 'the new owner'
  return (
    <ConfirmAction
      open={row !== null}
      title={`Transfer “${agentName}”?`}
      body={row ? `${ownerLabel(row)} owns it now. Pick who owns it from now on.` : undefined}
      confirmLabel="Transfer"
      busyLabel="Transferring…"
      tone="primary"
      busy={busy}
      confirmDisabled={owner === null || same}
      initialFocusId="adm-ag-transfer-owner"
      onCancel={onCancel}
      onConfirm={() => row && owner && onConfirm(row, owner)}
    >
      {row && (
        <div className="tw:flex tw:flex-col tw:gap-3">
          <FormGroup>
            <Label htmlFor="adm-ag-transfer-owner">New owner</Label>
            <OwnerPicker
              api={api}
              id="adm-ag-transfer-owner"
              value={owner}
              disabled={busy}
              onChange={setOwner}
            />
          </FormGroup>
          {same ? (
            <small>{ownerLabel(row)} already owns it. Pick someone else.</small>
          ) : (
            owner && (
              <ul className="tw:m-0 tw:flex tw:flex-col tw:gap-1 tw:pl-5">
                {consequences(row, next).map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            )
          )}
        </div>
      )}
    </ConfirmAction>
  )
}
