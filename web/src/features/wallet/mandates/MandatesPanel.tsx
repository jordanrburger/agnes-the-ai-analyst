import { AppLink } from '../../../patterns/AppLink'
import { Button } from '@keboola/design'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import { IndexSection } from '../../../patterns'
import { useUrlSearchTerm } from '../../../patterns/listState'
import { exposureApi, exposureKeys } from '../api/exposure'
import type { FundingUsersApi } from '../api/fundingUsers'
import {
  mandatesKeys,
  type FinanceMandate,
  type MandateControlResult,
  type MandateState,
  type MandatesApi,
} from '../api/mandates'
import { purchasesKeys } from '../api/purchases'
import { errorText } from '../format'
import { ControlResultDialog } from '../shell/ControlResultDialog'
import { useInvalidateWallet } from '../shell/WalletHeaderActions'
import type { Toast } from '../shell/toast'
import { useWalletApi } from '../shell/useWalletOverview'
import { AsOf, ContainmentDialog, agentLabel, personLabel, utcText, type ControlState } from '../ui'
import { mandateColumns } from './columns'
import { MandateFilters, type MandateFilterNames } from './MandateFilters'
import { PaymentWindowNote } from './PaymentWindow'
import type { MandateIdKey, MandateSearch } from './search'
import { pluralize } from '../../../patterns/pluralize'

export interface MandatesPanelProps {
  client: MandatesApi
  fundingUsers: FundingUsersApi
  canControl: boolean
  search: MandateSearch
  onSearch: (search: MandateSearch) => void
  toast: Toast
}

function mandateState(state: MandateState): ControlState {
  return {
    status: state.status,
    reason: state.revoke_reason,
    revoked_by: state.revoked_by ? personLabel(state.revoked_by) : null,
    revoked_at: state.revoked_at ? utcText(state.revoked_at) : null,
  }
}

function namesFromRows(rows: FinanceMandate[]): MandateFilterNames {
  const names: Required<MandateFilterNames> = { user: {}, agent: {}, mandate: {} }
  for (const m of rows) {
    names.user[m.funding_user.id] = personLabel(m.funding_user)
    names.agent[m.agent.id] = agentLabel(m.agent)
    names.mandate[m.id] = m.task || m.id
  }
  return names
}

function countLabel(total: number): string {
  return pluralize(total, 'mandate')
}

function CreationNote() {
  return (
    <p role="note" aria-label="Where mandates come from" className="tw:text-muted-foreground">
      People give their agents Spending Mandates on <AppLink href="/agents">Agents</AppLink> or with{' '}
      <code>agnes wallet mandate create</code>. Here you can see and revoke them.
    </p>
  )
}

export function RevokeMandate({
  client,
  mandate,
  onClose,
}: {
  client: MandatesApi
  mandate: FinanceMandate
  onClose: () => void
}) {
  const api = useWalletApi()
  const queryClient = useQueryClient()
  const invalidateWallet = useInvalidateWallet()
  const [result, setResult] = useState<MandateControlResult | null>(null)
  const exposure = useQuery({
    queryKey: exposureKeys.get('mandate', mandate.id),
    queryFn: () => exposureApi(api).get('mandate', mandate.id),
    enabled: result === null,
  })
  const revoke = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: (reason: string) => client.revoke(mandate.id, reason),
    onSuccess: (r) => {
      setResult(r)
      return Promise.all([
        invalidateWallet(),
        queryClient.invalidateQueries({ queryKey: mandatesKeys.all }),
        queryClient.invalidateQueries({ queryKey: purchasesKeys.all }),
      ])
    },
  })
  if (result)
    return (
      <ControlResultDialog
        title="Mandate revoked"
        before={mandateState(result.before)}
        after={mandateState(result.after)}
        exposureBefore={result.exposure_before}
        exposure={result.exposure}
        afterIsCurrent={result.after_is_current}
        onClose={onClose}
      />
    )
  return (
    <ContainmentDialog
      open
      control="revoke_mandate"
      scopeLabel={`the Spending Mandate “${mandate.task || mandate.id}” of ${agentLabel(mandate.agent)}`}
      exposure={exposure.data}
      exposureError={exposure.isError ? errorText(exposure.error) : null}
      reasonRequired
      busy={revoke.isPending}
      error={revoke.isError ? errorText(revoke.error) : null}
      onCancel={onClose}
      onConfirm={(reason) => revoke.mutate(reason)}
    />
  )
}

export function MandatesPanel({
  client,
  fundingUsers,
  canControl,
  search,
  onSearch,
  toast,
}: MandatesPanelProps) {
  const [picked, setPicked] = useState<MandateFilterNames>({})
  const [revoking, setRevoking] = useState<FinanceMandate | null>(null)
  const query = {
    status: search.status,
    user: search.user,
    agent: search.agent,
    mandate: search.mandate,
    q: search.q,
  }
  const { term, setTerm } = useUrlSearchTerm('q', { search })
  const mandates = useInfiniteQuery({
    queryKey: mandatesKeys.list(query),
    queryFn: ({ pageParam }) => client.list(query, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.last_page ? undefined : (last.next_cursor ?? undefined)),
  })
  const pages = useMemo(() => mandates.data?.pages ?? [], [mandates.data])
  const loaded = useMemo(() => pages.flatMap((page) => page.mandates), [pages])
  const first = pages[0]
  const last = pages[pages.length - 1]
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = mandates

  const names = useMemo(() => {
    const fromRows = namesFromRows(loaded)
    const merged: MandateFilterNames = {}
    for (const key of ['user', 'agent', 'mandate'] as const)
      merged[key] = { ...fromRows[key], ...picked[key] }
    return merged
  }, [loaded, picked])

  const onName = (key: MandateIdKey, id: string, name: string) =>
    setPicked((current) => ({ ...current, [key]: { ...current[key], [id]: name } }))
  const closeRevoke = useCallback(() => setRevoking(null), [])
  const columns = mandateColumns({
    canControl,
    onUser: (user) => onSearch({ ...search, user }),
    onAgent: (agent) => onSearch({ ...search, agent }),
    onRevoke: setRevoking,
    onCopied: (ok) =>
      ok ? toast('Mandate ID copied', 'success') : toast('Could not copy the mandate ID', 'error'),
  })

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <CreationNote />
      {loaded[0] && <PaymentWindowNote mandate={loaded[0]} />}
      <MandateFilters
        search={search}
        onChange={onSearch}
        names={names}
        onName={onName}
        fundingUsers={fundingUsers}
      />
      <IndexSection
        title="Spending Mandates"
        search={{
          label: 'Search mandates',
          placeholder: 'Task, agent or person…',
          value: term,
          onChange: setTerm,
          server: true,
        }}
        meta={
          first ? (
            <span className="tw:inline-flex tw:flex-wrap tw:gap-2">
              <span>{countLabel(first.total)}</span>
              <AsOf at={first.as_of} />
            </span>
          ) : undefined
        }
        query={{
          data: mandates.data ? loaded : undefined,
          isPending: mandates.isPending,
          isError: mandates.isError,
          error: mandates.error,
        }}
        body={{
          columns,
          rowKey: (m) => m.id,
          messages: {
            loading: 'Loading mandates…',
            empty: search.mandate
              ? 'This mandate is not in the list. It may not exist or match the other filters.'
              : 'No mandates match these filters.',
            failed: mandates.error
              ? 'Failed to load mandates: ' + errorText(mandates.error)
              : undefined,
          },
          footer:
            loaded.length > 0 ? (
              <div className="tw:flex tw:items-center tw:gap-3 tw:py-3">
                {hasNextPage ? (
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    disabled={isFetchingNextPage}
                    onClick={() => void fetchNextPage()}
                  >
                    {isFetchingNextPage ? 'Loading…' : 'Load more'}
                  </Button>
                ) : (
                  last?.last_page && (
                    <span className="tw:text-muted-foreground" role="status">
                      All loaded
                    </span>
                  )
                )}
                {mandates.isFetchNextPageError && (
                  <span role="alert" className="tw:text-destructive">
                    Failed to load more mandates: {errorText(mandates.error)}
                  </span>
                )}
              </div>
            ) : undefined,
        }}
      />
      {revoking && <RevokeMandate client={client} mandate={revoking} onClose={closeRevoke} />}
    </div>
  )
}
