import { Badge, Button } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import { Note } from '../../../patterns'
import { controlsApi, type WalletControlResult } from '../api/controls'
import type { WalletOverview } from '../api/overview'
import { errorText } from '../format'
import { PersonName, utcText } from '../ui'
import { ControlResultDialog, walletControlState } from './ControlResultDialog'
import { isWalletHref } from './network'
import { useWalletApi } from './useWalletOverview'
import { useInvalidateWallet } from './WalletHeaderActions'

type AttentionItem = WalletOverview['attention'][number]
export type LiveCondition = Extract<AttentionItem, { source: 'live' }>

const HALTED_EFFECT =
  'New Wallet Purchases are refused until someone checks the chain and resumes reconciliation.'

function haltedCondition(overview: WalletOverview): LiveCondition {
  return {
    source: 'live',
    key: 'reconciliation_halted:wallet',
    incident_key: 'reconciliation_halted:wallet',
    kind: 'reconciliation_halted',
    severity: 'urgent',
    title: 'Reconciliation halted',
    detail: overview.reconciliation.halted_reason ?? 'No reason was recorded.',
    since: overview.reconciliation.checked_at,
    entity_type: 'wallet',
    entity_id: '',
    action_label: 'Resume reconciliation',
    action_href: '/wallet/settings#reconciliation',
  }
}

export function liveConditions(overview: WalletOverview): LiveCondition[] {
  const live = overview.attention.filter((item): item is LiveCondition => item.source === 'live')
  const halted =
    overview.reconciliation.status === 'halted' &&
    !live.some((item) => item.kind === 'reconciliation_halted')
  const all = halted ? [haltedCondition(overview), ...live] : live
  return [
    ...all.filter((item) => item.severity === 'urgent'),
    ...all.filter((item) => item.severity !== 'urgent'),
  ]
}

function FrozenBanner({ overview }: { overview: WalletOverview }) {
  const at = overview.status_changed_at ? utcText(overview.status_changed_at) : null
  return (
    <section aria-label="Agent Wallet is frozen">
      <Note tone="warn">
        <div className="tw:flex tw:flex-col tw:gap-1">
          <strong>Agent Wallet is frozen</strong>
          <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-1">
            Frozen by <PersonName person={overview.status_changed_by} />
            <span>{at ? `on ${at}` : 'at a time that was not recorded'}</span>
          </span>
          <span>
            Reason: <span>{overview.status_reason || 'No reason was given'}</span>
          </span>
          <span>
            Every new purchase by every agent is refused. Signed payments can still settle, and
            purchased access already paid for keeps working.
          </span>
        </div>
      </Note>
    </section>
  )
}

function ResumeReconciliation() {
  const api = useWalletApi()
  const client = useMemo(() => controlsApi(api), [api])
  const invalidate = useInvalidateWallet()
  const [result, setResult] = useState<WalletControlResult | null>(null)
  const resume = useMutation({
    mutationFn: () => client.resumeScan(),
    onSuccess: (data) => {
      setResult(data)
      return invalidate()
    },
  })
  const close = useCallback(() => setResult(null), [])
  return (
    <>
      <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <Button
          type="button"
          size="small"
          variant="primary"
          disabled={resume.isPending}
          onClick={() => resume.mutate()}
        >
          {resume.isPending ? 'Resuming…' : 'Resume reconciliation'}
        </Button>
        {resume.isError && <span role="alert">{errorText(resume.error)}</span>}
      </span>
      {result && (
        <ControlResultDialog
          title="Reconciliation resumed"
          before={walletControlState(result.before)}
          after={walletControlState(result.after)}
          exposure={result.exposure}
          afterIsCurrent={result.after_is_current}
          onClose={close}
        />
      )}
    </>
  )
}

function ConditionBanner({ item, canControl }: { item: LiveCondition; canControl: boolean }) {
  const resumable = item.kind === 'reconciliation_halted' && canControl
  const action =
    !resumable && isWalletHref(item.action_href)
      ? { label: item.action_label, href: item.action_href, variant: 'primary' as const }
      : undefined
  return (
    <section aria-label={item.title}>
      <Note tone="warn" action={action}>
        <div className="tw:flex tw:flex-col tw:gap-1">
          <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <Badge color={item.severity === 'urgent' ? 'red' : 'amber-inverse'}>
              {item.severity === 'urgent' ? 'Urgent' : 'Warning'}
            </Badge>
            <strong>{item.title}</strong>
          </span>
          <span>{item.detail}</span>
          {item.kind === 'reconciliation_halted' && <span>{HALTED_EFFECT}</span>}
          {resumable && <ResumeReconciliation />}
        </div>
      </Note>
    </section>
  )
}

export function WalletBanners({ overview }: { overview: WalletOverview | undefined }) {
  if (!overview) return null
  const conditions = liveConditions(overview)
  const frozen = overview.status === 'frozen'
  if (!frozen && conditions.length === 0) return null
  return (
    <div className="tw:mb-4 tw:flex tw:flex-col tw:gap-2">
      {frozen && <FrozenBanner overview={overview} />}
      {conditions.map((item) => (
        <ConditionBanner key={item.key} item={item} canControl={overview.can_control} />
      ))}
    </div>
  )
}
