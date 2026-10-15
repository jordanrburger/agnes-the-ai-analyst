import { Badge, Button, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useMemo, useState } from 'react'
import { ConfirmAction } from '../../../patterns'
import { NOTE_MAX, noticesApi, noticesKeys, type WalletNotice } from '../api/notices'
import { errorText } from '../format'
import { MUTED } from '../shell/StatusBadge'
import { useInvalidateWallet } from '../shell/WalletHeaderActions'
import { useWalletApi } from '../shell/useWalletOverview'
import { PersonName, utcText } from '../ui'

const STATUS_BADGE = {
  open: { label: 'Open', color: 'amber-inverse' },
  acknowledged: { label: 'Acknowledged', color: 'gray-inverse' },
  resolved: { label: 'Resolved', color: 'green' },
} as const

function Who({
  label,
  person,
  at,
  automatic = false,
}: {
  label: string
  person: WalletNotice['acknowledged_by']
  at: string | null
  automatic?: boolean
}) {
  return (
    <div>
      <dt className={MUTED}>{label}</dt>
      <dd className="tw:m-0 tw:flex tw:flex-col">
        <PersonName person={person} automatic={automatic} />
        <span>{at ? utcText(at) : 'Time not recorded'}</span>
      </dd>
    </div>
  )
}

export function NoticeStatus({ notice }: { notice: WalletNotice }) {
  const badge = STATUS_BADGE[notice.status] ?? STATUS_BADGE.open
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <span>
        <Badge color={badge.color}>{badge.label}</Badge>
      </span>
      <dl className="tw:m-0 tw:flex tw:flex-col tw:gap-1">
        {notice.acknowledged_by && (
          <Who
            label="Acknowledged by"
            person={notice.acknowledged_by}
            at={notice.acknowledged_at}
          />
        )}
        {(notice.resolved_by || notice.resolved_automatically) && (
          <Who
            label="Resolved by"
            person={notice.resolved_by}
            at={notice.resolved_at}
            automatic={notice.resolved_automatically}
          />
        )}
        {notice.resolution_note && (
          <div>
            <dt className={MUTED}>Note</dt>
            <dd className="tw:m-0 tw:whitespace-pre-wrap">{notice.resolution_note}</dd>
          </div>
        )}
      </dl>
    </div>
  )
}

function useNoticeControl<T>(fn: (input: T) => Promise<unknown>) {
  const queryClient = useQueryClient()
  const invalidateWallet = useInvalidateWallet()
  return useMutation({
    meta: { errorShownInline: true },
    mutationFn: fn,
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: noticesKeys.all }),
        invalidateWallet(),
      ]),
  })
}

function ResolveDialog({
  onSubmit,
  onDismiss,
  pending,
  error,
}: {
  onSubmit: (note: string) => void
  onDismiss: () => void
  pending: boolean
  error: unknown
}) {
  const noteId = useId()
  const [note, setNote] = useState('')
  const length = note.trim().length
  const tooLong = length > NOTE_MAX
  return (
    <ConfirmAction
      open
      title="Resolve notice"
      body="Resolving takes this notice off the Needs action list. A condition that is still going on stays there until it ends."
      confirmLabel="Resolve notice"
      busyLabel="Resolving…"
      busy={pending}
      confirmDisabled={length === 0 || tooLong}
      tone="primary"
      onCancel={onDismiss}
      onConfirm={() => onSubmit(note)}
    >
      <label htmlFor={noteId}>What was done (required)</label>
      <Textarea
        id={noteId}
        value={note}
        onValueChange={setNote}
        minRows={3}
        state={tooLong ? 'error' : 'default'}
        aria-invalid={tooLong}
      />
      {tooLong && <span role="alert">{`The note is longer than ${NOTE_MAX} characters.`}</span>}
      {error !== null && error !== undefined && <span role="alert">{errorText(error)}</span>}
    </ConfirmAction>
  )
}

export function NoticeActions({ notice }: { notice: WalletNotice }) {
  const api = useWalletApi()
  const client = useMemo(() => noticesApi(api), [api])
  const [resolving, setResolving] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const acknowledge = useNoticeControl((id: string) => client.acknowledge(id))
  const resolve = useNoticeControl((note: string) => client.resolve(notice.id, note))
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      {notice.status === 'open' && (
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={acknowledge.isPending}
          onClick={() =>
            acknowledge.mutate(notice.id, { onSuccess: () => setDone('Notice acknowledged.') })
          }
        >
          Acknowledge
        </Button>
      )}
      {notice.status !== 'resolved' && (
        <Button type="button" variant="secondary" size="small" onClick={() => setResolving(true)}>
          Resolve
        </Button>
      )}
      {acknowledge.isError && <span role="alert">{errorText(acknowledge.error)}</span>}
      {done && <span role="status">{done}</span>}
      {resolving && (
        <ResolveDialog
          pending={resolve.isPending}
          error={resolve.error}
          onDismiss={() => {
            resolve.reset()
            setResolving(false)
          }}
          onSubmit={(note) =>
            resolve.mutate(note, {
              onSuccess: () => {
                setResolving(false)
                setDone('Notice resolved.')
              },
            })
          }
        />
      )}
    </div>
  )
}
