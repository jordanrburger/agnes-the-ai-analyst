import { Checkbox } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { ConfirmAction } from '../../../patterns'
import type { AccessApi, AccessView, FinanceAccess } from '../api/access'
import { errorText } from '../format'
import { ReasonField, reasonIsValid } from '../ui'
import { AtStake } from './AtStake'
import { accessName, sharingChoices } from './model'

export type SharingAction = 'narrow' | 'unlock' | 'reprovision'

const COPY: Record<SharingAction, { label: string; title: string; effect: string; done: string }> =
  {
    narrow: {
      label: 'Narrow and lock',
      title: 'Narrow who may call',
      effect:
        'Keep only the people below; everyone else loses access at their next call. The sharing is then locked, so the buying agent cannot widen it again until finance unlocks it.',
      done: 'Sharing narrowed and locked',
    },
    unlock: {
      label: 'Unlock',
      title: 'Unlock sharing of',
      effect: 'The buying agent and its owner may widen who can call this access again.',
      done: 'Sharing unlocked',
    },
    reprovision: {
      label: 'Reprovision',
      title: 'Reprovision',
      effect:
        'Re-runs the merchant setup from the response already paid for. No money moves; if nothing paid is waiting, it is refused.',
      done: 'Access reprovisioned',
    },
  }

function NarrowChoices({
  access,
  kept,
  onChange,
}: {
  access: FinanceAccess
  kept: string[]
  onChange: (kept: string[]) => void
}) {
  const toggle = (value: string, on: boolean) =>
    onChange(on ? [...kept, value] : kept.filter((v) => v !== value))
  return (
    <span className="tw:flex tw:flex-col tw:gap-2">
      <span>{COPY.narrow.effect}</span>
      <span>The buying agent always keeps access. Untick everyone else to keep only it.</span>
      {sharingChoices(access).map(({ value, label }) => (
        <Checkbox
          key={value}
          id={`wallet-narrow-${value}`}
          aria-label={label}
          checked={kept.includes(value)}
          onCheckedChange={(checked) => toggle(value, checked === true)}
          description={label}
        />
      ))}
    </span>
  )
}

export interface ConfirmAccessActionProps {
  client: AccessApi
  access: FinanceAccess
  action: SharingAction
  onCancel: () => void
  onDone: (title: string, view: AccessView | null) => Promise<void>
  onFailed: (text: string) => void
}

export function ConfirmAccessAction({
  client,
  access,
  action,
  onCancel,
  onDone,
  onFailed,
}: ConfirmAccessActionProps) {
  const [kept, setKept] = useState(() => sharingChoices(access).map((c) => c.value))
  const [reason, setReason] = useState('')
  const copy = COPY[action]
  const run = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: async (text: string): Promise<AccessView | null> => {
      if (action === 'narrow')
        return client.narrowAccess(access.access_id, kept.length > 0 ? kept : ['self'], text)
      if (action === 'unlock') {
        await client.unlockAccess(access.access_id, text)
        return null
      }
      return client.reprovisionAccess(access.access_id, text)
    },
    onSuccess: (view) => onDone(copy.done, view),
    onError: (e: Error) => onFailed(`${copy.label} failed: ${errorText(e)}`),
  })
  return (
    <ConfirmAction
      open
      title={`${copy.title} ${accessName(access)}?`}
      body={
        <span className="tw:flex tw:flex-col tw:gap-3">
          {action === 'narrow' ? (
            <NarrowChoices access={access} kept={kept} onChange={setKept} />
          ) : (
            <span>{copy.effect}</span>
          )}
          <AtStake access={access} />
          <ReasonField value={reason} required onChange={setReason} />
        </span>
      }
      confirmLabel={copy.label}
      busy={run.isPending}
      confirmDisabled={!reasonIsValid(reason)}
      tone="primary"
      onCancel={onCancel}
      onConfirm={() => run.mutate(reason.trim())}
    />
  )
}
