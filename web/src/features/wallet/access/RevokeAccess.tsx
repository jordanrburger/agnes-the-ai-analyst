import { Button, Textarea } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useEffect, useId, useState } from 'react'
import type { AccessApi, AccessView, FinanceAccess } from '../api/access'
import { errorText } from '../format'
import { REASON_MAX, agentLabel, reasonIsValid } from '../ui'
import { AtStake } from './AtStake'
import { accessName, buyingAgent } from './model'

const CONTINUES = [
  'Other purchased access and new purchases keep working',
  'Its purchases stay in the records',
]

export interface RevokeAccessProps {
  client: AccessApi
  access: FinanceAccess
  onCancel: () => void
  onDone: (view: AccessView) => Promise<void>
}

export function RevokeAccess({ client, access, onCancel, onDone }: RevokeAccessProps) {
  const titleId = useId()
  const reasonId = useId()
  const [reason, setReason] = useState('')
  const revoke = useMutation({
    mutationFn: (text: string) => client.revokeAccess(access.access_id, text),
    onSuccess: (view) => onDone(view),
  })
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onCancel()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onCancel])
  const name = accessName(access)
  const tooLong = reason.trim().length > REASON_MAX
  const canConfirm = !revoke.isPending && reasonIsValid(reason)
  return (
    <div
      className="modal-backdrop is-open"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      onClick={(e) => e.target === e.currentTarget && onCancel()}
    >
      <div className="modal-card tw:flex tw:flex-col tw:gap-3">
        <h3 id={titleId}>Revoke purchased access</h3>
        <p className="sub">
          {name} bought by {agentLabel(buyingAgent(access))}
        </p>
        <section aria-label="What stops" className="tw:flex tw:flex-col tw:gap-1">
          <strong>What stops</strong>
          <span>
            {`Every call to the ${name} through Agnes is refused, for ${agentLabel(buyingAgent(access))} and everyone it is shared with. No sharing change or renewal undoes it.`}
          </span>
        </section>
        <section aria-label="What keeps running" className="tw:flex tw:flex-col tw:gap-1">
          <strong>What keeps running</strong>
          <ul className="tw:m-0 tw:pl-5">
            {CONTINUES.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </section>
        <AtStake access={access} />
        <div className="tw:flex tw:flex-col tw:gap-1">
          <label htmlFor={reasonId}>Reason (required)</label>
          <Textarea
            id={reasonId}
            value={reason}
            onValueChange={setReason}
            minRows={2}
            state={tooLong ? 'error' : 'default'}
            aria-invalid={tooLong}
            aria-required
          />
          {tooLong && (
            <span role="alert">{`The reason is longer than ${REASON_MAX} characters.`}</span>
          )}
        </div>
        {revoke.isError && <p role="alert">{errorText(revoke.error)}</p>}
        <div className="modal-actions">
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="danger"
            disabled={!canConfirm}
            onClick={() => revoke.mutate(reason.trim())}
          >
            Revoke access
          </Button>
        </div>
      </div>
    </div>
  )
}
