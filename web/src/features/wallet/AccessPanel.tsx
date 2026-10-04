import { Badge, Button, Checkbox, FormGroup, Label } from '@keboola/design'
import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  ConfirmAction,
  IndexSection,
  Note,
  RowActions,
  type Column,
  type RowAction,
} from '../../patterns'
import { accessKeys, type AccessApi, type FinanceAccess } from './api/access'
import { errorText, usd, when } from './format'
import { StatusBadge } from './shell/StatusBadge'
import type { Toast } from './shell/toast'

type Action = 'revoke' | 'narrow' | 'unlock' | 'reprovision'

type Generation = FinanceAccess['generations'][number]

interface Pending {
  access: FinanceAccess
  action: Action
}

const MUTED = 'tw:text-muted-foreground'

const STATUS_TEXT: Record<FinanceAccess['status'], string> = {
  provisioning: 'Paid for; the merchant is still setting it up.',
  active: 'Ready to call.',
  provisioning_failed:
    'Paid for, but setup failed at the merchant. Reprovision retries it without paying again.',
  failed: 'The purchase did not complete; nothing usable was bought.',
  expired: 'Past its lifetime; every call is refused.',
  revoked: 'Revoked by finance; every call is refused for good.',
}

const OUTCOME_TEXT: Record<Generation['outcome'], string> = {
  active: 'In use',
  pending: 'Being set up',
  superseded: 'Replaced by a newer one',
  failed_unpaid: 'Failed before payment',
  failed_paid: 'Paid, but setup failed',
  paid_lost_activation: 'Paid, but a newer one became active first',
}

const ACTION_TEXT: Record<Action, { label: string; title: string; effect: string }> = {
  revoke: {
    label: 'Revoke',
    title: 'Revoke',
    effect:
      'Every later call is refused and no sharing change or renewal undoes it. The remaining balance is not refunded.',
  },
  narrow: {
    label: 'Narrow and lock',
    title: 'Narrow who may call',
    effect:
      'Keep only the people below; everyone else loses access at their next call. The sharing is then locked, so the buying agent cannot widen it again until finance unlocks it.',
  },
  unlock: {
    label: 'Unlock',
    title: 'Unlock sharing of',
    effect: 'The buying agent and its owner may widen who can call this access again.',
  },
  reprovision: {
    label: 'Reprovision',
    title: 'Reprovision',
    effect:
      'Re-runs the merchant setup from the response already paid for. No money moves; if nothing paid is waiting, it is refused.',
  },
}

const DONE: Record<Action, string> = {
  revoke: 'Access revoked',
  narrow: 'Sharing narrowed and locked',
  unlock: 'Sharing unlocked',
  reprovision: 'Access reprovisioned',
}

function accessName(a: FinanceAccess): string {
  return `${a.merchant_name} access`
}

function groupName(a: FinanceAccess, id: string): string {
  return a.group_names[id] ?? 'a deleted group'
}

function sharingText(a: FinanceAccess): string {
  if (a.sharing.everyone) return 'Everyone'
  if (a.sharing.group_ids.length === 0) return 'Only the buying agent'
  return `Groups: ${a.sharing.group_ids.map((id) => groupName(a, id)).join(', ')}`
}

function Balance({ a }: { a: FinanceAccess }) {
  if (a.balance_status !== 'ok' || a.balance_usd === null)
    return <span title="The merchant's balance could not be read; this is not zero.">Unknown</span>
  return (
    <div className="tw:flex tw:flex-col">
      <span>{usd(a.balance_usd)}</span>
      {a.balance_observed_at && <span className={MUTED}>as of {when(a.balance_observed_at)}</span>}
    </div>
  )
}

function Generations({ a }: { a: FinanceAccess }) {
  if (a.generations.length === 0) return <span className={MUTED}>—</span>
  return (
    <ul className="tw:m-0 tw:list-none tw:p-0">
      {a.generations.map((g) => (
        <li key={g.generation}>
          #{g.generation} {OUTCOME_TEXT[g.outcome]} ({usd(g.amount_usd)})
        </li>
      ))}
    </ul>
  )
}

function Calls({ a }: { a: FinanceAccess }) {
  const u = a.usage
  const failed = u.denied + u.upstream_error + u.timeout + u.cancelled + u.unknown
  return (
    <div className="tw:flex tw:flex-col">
      <span>{u.total === 1 ? '1 call' : `${u.total} calls`}</span>
      {u.total > 0 && (
        <span className={MUTED}>
          {u.ok} succeeded, {failed} did not
          {u.started > 0 ? `, ${u.started} still running` : ''}
        </span>
      )}
    </div>
  )
}

const ACCESS_COLUMNS: Column<FinanceAccess>[] = [
  { id: 'merchant', header: 'Merchant', cell: (a) => a.merchant_name },
  {
    id: 'agent',
    header: 'Bought by',
    cell: (a) => a.buying_agent_name ?? <span className={MUTED}>A deleted agent</span>,
  },
  {
    id: 'funder',
    header: 'Paid from the allowance of',
    cell: (a) => (
      <div className="tw:flex tw:flex-col">
        <span>{a.funding_user_name ?? a.funding_user_email ?? 'A deleted user'}</span>
        {a.funding_user_name && a.funding_user_email && (
          <span className={MUTED}>{a.funding_user_email}</span>
        )}
      </div>
    ),
  },
  {
    id: 'status',
    header: 'Status',
    cell: (a) => (
      <div className="tw:flex tw:flex-col tw:gap-1">
        <StatusBadge value={a.status} />
        <span className={MUTED}>{STATUS_TEXT[a.status]}</span>
        {a.revoked_reason && <span className={MUTED}>Reason: {a.revoked_reason}</span>}
      </div>
    ),
  },
  { id: 'expires', header: 'Expires', cell: (a) => when(a.expires_at) },
  { id: 'balance', header: 'Balance at the merchant', cell: (a) => <Balance a={a} /> },
  {
    id: 'sharing',
    header: 'Who may call',
    cell: (a) => (
      <div className="tw:flex tw:flex-col tw:gap-1">
        <span>{sharingText(a)}</span>
        {a.sharing.locked && (
          <span title="Finance locked the sharing; it can only be narrowed until unlocked.">
            <Badge color="blue-inverse">Locked</Badge>
          </span>
        )}
      </div>
    ),
  },
  { id: 'generations', header: 'Purchases', cell: (a) => <Generations a={a} /> },
  { id: 'calls', header: 'Calls', cell: (a) => <Calls a={a} /> },
]

function rowActions(a: FinanceAccess, start: (action: Action) => void, busy: boolean): RowAction[] {
  if (a.status === 'revoked') return []
  const name = accessName(a)
  const actions: RowAction[] = []
  if (a.reprovisionable)
    actions.push({
      label: 'Reprovision',
      title: `Reprovision ${name}`,
      disabled: busy,
      onClick: () => start('reprovision'),
    })
  actions.push({
    label: 'Narrow',
    title: `Narrow who may call ${name}`,
    disabled: busy,
    onClick: () => start('narrow'),
  })
  if (a.sharing.locked)
    actions.push({
      label: 'Unlock',
      title: `Unlock sharing of ${name}`,
      disabled: busy,
      onClick: () => start('unlock'),
    })
  actions.push({
    label: 'Revoke',
    tone: 'danger',
    title: `Revoke ${name}`,
    disabled: busy,
    onClick: () => start('revoke'),
  })
  return actions
}

function currentSharing(a: FinanceAccess): string[] {
  return [
    ...(a.sharing.everyone ? ['everyone'] : []),
    ...a.sharing.group_ids.map((id) => `group:${id}`),
  ]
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
  const options = currentSharing(access)
  const toggle = (value: string, on: boolean) =>
    onChange(on ? [...kept, value] : kept.filter((v) => v !== value))
  return (
    <span className="tw:flex tw:flex-col tw:gap-2">
      <span>{ACTION_TEXT.narrow.effect}</span>
      <span>The buying agent always keeps access. Untick everyone else to keep only it.</span>
      {options.map((value) => {
        const label =
          value === 'everyone' ? 'Everyone' : groupName(access, value.slice('group:'.length))
        return (
          <Checkbox
            key={value}
            id={`wallet-narrow-${value}`}
            aria-label={label}
            checked={kept.includes(value)}
            onCheckedChange={(checked) => toggle(value, checked === true)}
            description={label}
          />
        )
      })}
    </span>
  )
}

export function AccessPanel({ client, toast }: { client: AccessApi; toast: Toast }) {
  const queryClient = useQueryClient()
  const [pending, setPending] = useState<Pending | null>(null)
  const [reason, setReason] = useState('')
  const [kept, setKept] = useState<string[]>([])
  const [result, setResult] = useState<string | null>(null)
  const accesses = useInfiniteQuery({
    queryKey: accessKeys.all,
    queryFn: ({ pageParam }) => client.accesses(pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) => last.next_offset ?? undefined,
  })
  const rows = accesses.data
    ? [
        ...accesses.data.pages
          .flatMap((page) => page.accesses)
          .reduce((byId, row) => byId.set(row.access_id, row), new Map<string, FinanceAccess>())
          .values(),
      ]
    : undefined

  const act = useMutation({
    mutationFn: async ({ access, action }: Pending): Promise<void> => {
      if (action === 'revoke') await client.revokeAccess(access.access_id, reason.trim())
      else if (action === 'narrow')
        await client.narrowAccess(access.access_id, kept.length > 0 ? kept : ['self'])
      else if (action === 'unlock') await client.unlockAccess(access.access_id)
      else await client.reprovisionAccess(access.access_id)
    },
    onSuccess: (_r, { access, action }) => {
      const text = `${DONE[action]}: ${accessName(access)} bought by ${access.buying_agent_name ?? 'a deleted agent'}.`
      setResult(text)
      toast(DONE[action], 'success')
      setPending(null)
      return queryClient.invalidateQueries({ queryKey: accessKeys.all })
    },
    onError: (e: Error, { action }) => {
      setPending(null)
      setResult(`${ACTION_TEXT[action].label} failed: ${e.message}`)
      toast(`${ACTION_TEXT[action].label} failed: ${e.message}`, 'error')
    },
  })

  const start = (access: FinanceAccess, action: Action) => {
    setReason('')
    setKept(currentSharing(access))
    setPending({ access, action })
  }

  const text = pending ? ACTION_TEXT[pending.action] : null
  const blocked = pending?.action === 'revoke' && reason.trim() === ''

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <Note tone="neutral">
        Access an agent bought from a merchant, paid once from a person&apos;s allowance. Finance
        can narrow who may call it, unlock it, revoke it for good, or re-run a setup that failed
        after payment.
      </Note>
      {result && (
        <div role="status">
          <Note tone="neutral">{result}</Note>
        </div>
      )}
      <IndexSection
        title="Purchased access"
        query={{
          data: rows,
          isPending: accesses.isPending,
          isError: accesses.isError && !accesses.isFetchNextPageError,
          error: accesses.isFetchNextPageError ? null : accesses.error,
        }}
        count={{ noun: 'access' }}
        body={{
          columns: ACCESS_COLUMNS,
          rowKey: (a) => a.access_id,
          rowActions: (a) => (
            <RowActions actions={rowActions(a, (action) => start(a, action), act.isPending)} />
          ),
          messages: {
            loading: 'Loading purchased access…',
            empty: 'No agent has bought access from a merchant yet.',
            failed: accesses.error
              ? 'Failed to load purchased access: ' + errorText(accesses.error)
              : undefined,
          },
        }}
      />
      {accesses.isFetchNextPageError && (
        <p role="alert">Failed to load more purchased access: {errorText(accesses.error)}</p>
      )}
      {accesses.hasNextPage && (
        <Button
          type="button"
          variant="outline"
          size="small"
          disabled={accesses.isFetchingNextPage}
          onClick={() => void accesses.fetchNextPage()}
        >
          {accesses.isFetchingNextPage ? 'Loading…' : 'Load more'}
        </Button>
      )}
      <ConfirmAction
        open={pending !== null}
        title={pending && text ? `${text.title} ${accessName(pending.access)}?` : ''}
        body={
          pending && text ? (
            pending.action === 'narrow' ? (
              <NarrowChoices access={pending.access} kept={kept} onChange={setKept} />
            ) : pending.action === 'revoke' ? (
              <span className="tw:flex tw:flex-col tw:gap-2">
                <span>{text.effect}</span>
                <FormGroup>
                  <Label htmlFor="wallet-access-reason">
                    Reason <Label.Required />
                  </Label>
                  <FormGroup.Textarea
                    id="wallet-access-reason"
                    value={reason}
                    maxLength={500}
                    onValueChange={setReason}
                  />
                </FormGroup>
              </span>
            ) : (
              text.effect
            )
          ) : undefined
        }
        confirmLabel={text?.label ?? ''}
        busy={act.isPending || blocked}
        tone={pending?.action === 'revoke' ? 'danger' : 'primary'}
        onCancel={() => setPending(null)}
        onConfirm={() => pending && act.mutate(pending)}
      />
    </div>
  )
}
