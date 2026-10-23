import { Badge } from '@keboola/design'
import { Note } from '../../../patterns'
import type { WalletOverview } from '../api/overview'
import { PersonName, utcText } from '../ui'
import { isWalletHref } from './network'

type AttentionItem = WalletOverview['action_items'][number]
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
  const live = overview.action_items.filter((item): item is LiveCondition => item.source === 'live')
  const halted =
    overview.reconciliation.status === 'halted' &&
    !live.some((item) => item.kind === 'reconciliation_halted')
  const all = (halted ? [haltedCondition(overview), ...live] : live).map((item) =>
    item.kind === 'reconciliation_halted' && !overview.can_control
      ? { ...item, action_label: 'Open reconciliation settings' }
      : item,
  )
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

function ConditionBanner({ item }: { item: LiveCondition }) {
  const action = isWalletHref(item.action_href)
    ? { label: item.action_label, href: item.action_href, variant: 'primary' as const }
    : undefined
  return (
    <section aria-label={item.title}>
      <Note tone="warn" action={action}>
        <div className="tw:flex tw:flex-col tw:gap-1">
          <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <Badge color={item.severity === 'urgent' ? 'orange-inverse' : 'amber-inverse'}>
              {item.severity === 'urgent' ? 'Urgent' : 'Warning'}
            </Badge>
            <strong>{item.title}</strong>
          </span>
          <span>{item.detail}</span>
          {item.kind === 'reconciliation_halted' && <span>{HALTED_EFFECT}</span>}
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
        <ConditionBanner key={item.key} item={item} />
      ))}
    </div>
  )
}
