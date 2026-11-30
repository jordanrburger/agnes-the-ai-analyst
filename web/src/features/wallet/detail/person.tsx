import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { ApiError } from '../../../api/errors'
import {
  FactList,
  IndexBody,
  type Column,
  type DetailSection,
  type OverflowMenuItem,
  type PageHeaderStatus,
  type FailedQuery,
  type QueryLike,
} from '../../../patterns'
import {
  allowancesApi,
  allowancesKeys,
  type Allowance,
  type AllowanceControlResult,
} from '../api/allowances'
import { exposureApi, exposureKeys } from '../api/exposure'
import { mandatesApi, mandatesKeys, type FinanceMandate } from '../api/mandates'
import { peopleApi, peopleKeys } from '../api/people'
import { purchasesApi, purchasesKeys } from '../api/purchases'
import { allowanceControlState } from '../allowances/controlState'
import { headroom } from '../allowances/usage'
import { errorText } from '../format'
import { MANDATE_STATUS_TEXT } from '../mandates/columns'
import { SpaLink } from '../purchases/SpaLink'
import { validId } from '../purchases/search'
import { ControlResultDialog } from '../shell/ControlResultDialog'
import { MUTED, walletStatus } from '../shell/StatusBadge'
import { useInvalidateWallet } from '../shell/WalletHeaderActions'
import { useWalletApi } from '../shell/useWalletOverview'
import {
  AgentName,
  ContainmentDialog,
  CopyButton,
  PersonName,
  money,
  personLabel,
  utcText,
  type PersonRef,
} from '../ui'
import { mandateHref } from './hrefs'
import { RecordPurchases } from './RecordPurchases'

export interface PersonRecord {
  person: PersonRef
  allowance: Allowance | null
  funding: boolean
}

export const PERSON_NOT_FOUND = 'No person has this id'

const NOT_FOUND = new ApiError(PERSON_NOT_FOUND, 404)

const USAGE_NOTE =
  'Usage counts purchases by purchase date, UTC; pending means reserved or signed and not yet settled. What is left is not guaranteed: Spending Mandates, merchant limits and the wallet balance also limit what an agent can spend.'

export function usePersonRecord(userId: string): QueryLike<PersonRecord> & FailedQuery {
  const api = useWalletApi()
  const valid = validId(userId) !== undefined
  const allowances = useQuery({
    queryKey: allowancesKeys.all,
    queryFn: () => allowancesApi(api).list(),
    enabled: valid,
  })
  const mandates = useQuery({
    queryKey: mandatesKeys.page({ user: userId }),
    queryFn: () => mandatesApi(api).list({ user: userId }, null),
    enabled: valid,
  })
  const purchases = useQuery({
    queryKey: purchasesKeys.page({ user: userId }),
    queryFn: () => purchasesApi(api).list({ user: userId }),
    enabled: valid,
  })
  const directory = useQuery({
    queryKey: peopleKeys.get(userId),
    queryFn: () => peopleApi(api).get(userId),
    enabled: valid,
  })
  const refetch = () =>
    Promise.all([
      allowances.refetch(),
      mandates.refetch(),
      purchases.refetch(),
      directory.refetch(),
    ])
  if (!valid) return { refetch, data: undefined, isPending: false, isError: true, error: NOT_FOUND }
  if (allowances.isPending)
    return { refetch, data: undefined, isPending: true, isError: false, error: null }
  const allowance = allowances.data?.find((a) => a.user.id === userId) ?? null
  if (allowance)
    return {
      refetch,
      data: { person: allowance.user, allowance, funding: true },
      isPending: false,
      isError: false,
      error: null,
    }
  if (allowances.isError)
    return { refetch, data: undefined, isPending: false, isError: true, error: allowances.error }
  const funder =
    mandates.data?.mandates[0]?.funding_user ?? purchases.data?.purchases[0]?.funding_user
  if (funder)
    return {
      refetch,
      data: { person: funder, allowance: null, funding: true },
      isPending: false,
      isError: false,
      error: null,
    }
  if (mandates.isPending || purchases.isPending)
    return { refetch, data: undefined, isPending: true, isError: false, error: null }
  if (directory.data)
    return {
      refetch,
      data: { person: directory.data, allowance: null, funding: false },
      isPending: false,
      isError: false,
      error: null,
    }
  if (directory.isPending)
    return { refetch, data: undefined, isPending: true, isError: false, error: null }
  const missing = directory.error instanceof ApiError && directory.error.status === 404
  const failed = (missing ? null : directory.error) ?? mandates.error ?? purchases.error
  if (failed) return { refetch, data: undefined, isPending: false, isError: true, error: failed }
  return { refetch, data: undefined, isPending: false, isError: true, error: NOT_FOUND }
}

function Usage({
  limit,
  used,
  pending,
  period,
}: {
  limit: string
  used: string
  pending: string
  period: string
}) {
  const left = headroom(limit, used, pending)
  return (
    <span className="tw:flex tw:flex-col tw:gap-1">
      <span>{`${money(used)} used + ${money(pending)} pending of ${money(limit)}`}</span>
      <span className={MUTED}>
        {left.kind === 'left'
          ? `up to ${money(left.usd)} left`
          : left.kind === 'none'
            ? `Nothing left ${period}`
            : 'What is left is unknown'}
      </span>
    </span>
  )
}

function Frozen({ allowance }: { allowance: Allowance }) {
  return (
    <span className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <span className="tw:inline-flex tw:gap-1">
        <span className={MUTED}>by</span>
        <PersonName person={allowance.frozen_by} />
      </span>
      <span className={MUTED}>
        {allowance.frozen_at ? utcText(allowance.frozen_at) : 'Time not recorded'}
      </span>
      <span className="tw:whitespace-pre-wrap tw:break-words">
        {allowance.frozen_reason || 'No reason recorded'}
      </span>
    </span>
  )
}

function AllowanceBody({ allowance }: { allowance: Allowance | null }) {
  if (!allowance)
    return (
      <p>
        No Spending Allowance is set for this person, so agents cannot buy anything they would fund.
      </p>
    )
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList
        facts={[
          {
            label: 'Today',
            value: (
              <Usage
                limit={allowance.daily_usd}
                used={allowance.used_today_usd}
                pending={allowance.pending_today_usd}
                period="today"
              />
            ),
          },
          {
            label: 'This month',
            value: (
              <Usage
                limit={allowance.monthly_usd}
                used={allowance.used_month_usd}
                pending={allowance.pending_month_usd}
                period="this month"
              />
            ),
          },
          ...(allowance.frozen
            ? [{ label: 'Frozen', value: <Frozen allowance={allowance} /> }]
            : []),
          { label: 'Set by', value: <PersonName person={allowance.set_by} /> },
          { label: 'Updated', value: utcText(allowance.updated_at) ?? 'Time not recorded' },
        ]}
      />
      <p className={`${MUTED} tw:text-sm`}>{USAGE_NOTE}</p>
    </div>
  )
}

const MANDATE_COLUMNS: Column<FinanceMandate>[] = [
  {
    id: 'task',
    header: 'Task',
    cell: (m) => (
      <span className="tw:flex tw:flex-col">
        <SpaLink href={mandateHref(m.id)}>{m.task || m.id}</SpaLink>
        <span className={`${MUTED} tw:text-sm`}>Stated by the agent</span>
      </span>
    ),
  },
  { id: 'agent', header: 'Agent', cell: (m) => <AgentName agent={m.agent} /> },
  { id: 'status', header: 'Status', cell: (m) => MANDATE_STATUS_TEXT[m.status] },
  {
    id: 'remaining',
    header: 'Mandate remaining',
    cell: (m) =>
      m.mandate_remaining_usd === null ? (
        <span className={MUTED}>None</span>
      ) : (
        money(m.mandate_remaining_usd)
      ),
  },
  { id: 'expires', header: 'Expires', cell: (m) => utcText(m.expires_at) ?? 'Unknown' },
]

function PersonMandates({ userId }: { userId: string }) {
  const api = useWalletApi()
  const query = useQuery({
    queryKey: mandatesKeys.page({ user: userId }),
    queryFn: () => mandatesApi(api).list({ user: userId }, null),
  })
  const rows = query.data?.mandates
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <IndexBody
        columns={MANDATE_COLUMNS}
        rows={rows}
        rowKey={(m) => m.id}
        state={
          query.isPending ? 'loading' : query.isError ? 'failed' : rows?.length ? 'ready' : 'empty'
        }
        messages={{
          loading: 'Loading mandates…',
          empty: 'This person has given no agent a Spending Mandate.',
          failed: `Failed to load mandates: ${query.error ? errorText(query.error) : 'unknown error'}`,
        }}
      />
      {query.data && !query.data.last_page && (
        <SpaLink href={`/wallet/mandates?${new URLSearchParams({ user: userId }).toString()}`}>
          View all mandates
        </SpaLink>
      )}
    </div>
  )
}

export function usePersonControls(record: PersonRecord | undefined, canControl: boolean) {
  const api = useWalletApi()
  const queryClient = useQueryClient()
  const invalidateWallet = useInvalidateWallet()
  const client = useMemo(() => allowancesApi(api), [api])
  const [open, setOpen] = useState(false)
  const [result, setResult] = useState<AllowanceControlResult | null>(null)
  const person = record?.person
  const allowance = record?.allowance ?? null
  const userId = person?.id ?? ''
  const exposure = useQuery({
    queryKey: exposureKeys.get('user', userId),
    queryFn: () => exposureApi(api).get('user', userId),
    enabled: open && result === null,
  })
  const freeze = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: (reason: string) => client.freeze(userId, { frozen: true, reason }),
    onSuccess: (r) => {
      setResult(r)
      return Promise.all([
        invalidateWallet(),
        queryClient.invalidateQueries({ queryKey: allowancesKeys.all }),
      ])
    },
  })
  const close = () => {
    setOpen(false)
    setResult(null)
    freeze.reset()
  }
  const controllable = canControl && person && allowance && !person.deleted
  const menu: OverflowMenuItem[] = !controllable
    ? []
    : allowance.frozen
      ? [{ label: 'Unfreeze on Spending Allowances', href: '/wallet/allowances' }]
      : [{ label: 'Freeze allowance', danger: true, onSelect: () => setOpen(true) }]
  const dialogs =
    person && (result || open) ? (
      result ? (
        <ControlResultDialog
          title="Allowance frozen"
          before={allowanceControlState(result.before)}
          after={allowanceControlState(result.after)}
          exposureBefore={result.exposure_before}
          exposure={result.exposure}
          afterIsCurrent={result.after_is_current}
          onClose={close}
        />
      ) : (
        <ContainmentDialog
          open={open}
          control="freeze_person"
          scopeLabel={personLabel(person)}
          exposure={exposure.data}
          exposureError={exposure.isError ? errorText(exposure.error) : null}
          reasonRequired
          busy={freeze.isPending}
          error={freeze.isError ? errorText(freeze.error) : null}
          onCancel={close}
          onConfirm={(reason) => freeze.mutate(reason)}
        />
      )
    ) : null
  return { menu, dialogs }
}

export function personStatus(record: PersonRecord): PageHeaderStatus | undefined {
  if (record.person.deleted) return walletStatus('deleted')
  if (!record.allowance) return undefined
  return walletStatus(record.allowance.frozen ? 'frozen' : 'active')
}

export function personSections(userId: string) {
  return (record: PersonRecord): DetailSection[] => [
    {
      id: 'allowance',
      title: 'Spending Allowance',
      body: <AllowanceBody allowance={record.allowance} />,
    },
    { id: 'mandates', title: 'Spending Mandates', body: <PersonMandates userId={userId} /> },
    { id: 'purchases', title: 'Purchases', body: <RecordPurchases by="user" id={userId} /> },
  ]
}

export function personAside(record: PersonRecord): DetailSection[] {
  const { person } = record
  return [
    {
      id: 'facts',
      title: 'Person',
      body: (
        <FactList
          facts={[
            ...(person.email ? [] : [{ label: 'Email', value: 'Not recorded' }]),
            {
              label: 'User ID',
              value: (
                <span className="tw:inline-flex tw:items-center tw:gap-2">
                  {!person.deleted && <code>{person.id}</code>}
                  <CopyButton
                    value={person.id}
                    label={person.deleted ? 'Copy user ID' : `Copy user ID ${person.id}`}
                  />
                </span>
              ),
            },
          ]}
        />
      ),
    },
  ]
}
