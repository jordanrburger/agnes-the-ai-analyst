import { Button } from '@keboola/design'
import { useInfiniteQuery, useQueryClient, type InfiniteData } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import { ApiError } from '../../../api/errors'
import { IndexSection, Note, RowActions, type RowAction } from '../../../patterns'
import {
  accessKeys,
  type AccessApi,
  type AccessView,
  type FinanceAccess,
  type FinanceAccessList,
} from '../api/access'
import { exposureApi } from '../api/exposure'
import { errorText } from '../format'
import { ControlResultDialog } from '../shell/ControlResultDialog'
import { useInvalidateWallet } from '../shell/WalletHeaderActions'
import { useWalletApi } from '../shell/useWalletOverview'
import type { ExposureView } from '../ui'
import { ACCESS_COLUMNS } from './columns'
import { accessControlState, accessName, mergeAccessPages } from './model'
import { ConfirmAccessAction, type SharingAction } from './ConfirmAccessAction'
import { RevokeAccess } from './RevokeAccess'

export interface AccessPanelProps {
  client: AccessApi
  canControl: boolean
}

type Action = 'revoke' | SharingAction

interface Pending {
  access: FinanceAccess
  action: Action
}

export interface AccessOutcome {
  title: string
  access: FinanceAccess
  after: AccessView
  exposure: ExposureView | null
}

const LABEL: Record<Action, string> = {
  revoke: 'Revoke',
  narrow: 'Narrow',
  unlock: 'Unlock',
  reprovision: 'Reprovision',
}

function rowActions(a: FinanceAccess, start: (action: Action) => void): RowAction[] {
  if (a.status === 'revoked') return []
  const name = accessName(a)
  const action = (id: Action, title: string, tone?: 'danger'): RowAction => ({
    label: LABEL[id],
    title,
    tone,
    onClick: () => start(id),
  })
  return [
    ...(a.reprovisionable ? [action('reprovision', `Reprovision ${name}`)] : []),
    action('narrow', `Narrow who may call ${name}`),
    ...(a.sharing.locked ? [action('unlock', `Unlock sharing of ${name}`)] : []),
    action('revoke', `Revoke ${name}`, 'danger'),
  ]
}

function loadError(error: unknown): string {
  if (error instanceof ApiError && error.status === 403)
    return 'Purchased access is visible to holders of the Agent Wallet grant (Admins and finance). Finance Readers cannot see it yet.'
  return 'Failed to load purchased access: ' + errorText(error)
}

export function AccessPanel({ client, canControl }: AccessPanelProps) {
  const api = useWalletApi()
  const queryClient = useQueryClient()
  const invalidateWallet = useInvalidateWallet()
  const [pending, setPending] = useState<Pending | null>(null)
  const [outcome, setOutcome] = useState<AccessOutcome | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const accesses = useInfiniteQuery({
    queryKey: accessKeys.all,
    queryFn: ({ pageParam }) => client.accesses(pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) => last.next_offset ?? undefined,
  })
  const rows = useMemo(
    () => (accesses.data ? mergeAccessPages(accesses.data.pages) : undefined),
    [accesses.data],
  )

  const refreshed = useCallback(
    async (access: FinanceAccess, after: AccessView | null): Promise<AccessView> => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: accessKeys.all }),
        invalidateWallet(),
      ])
      if (after) return after
      const data = queryClient.getQueryData<InfiniteData<FinanceAccessList>>(accessKeys.all)
      const latest = data ? mergeAccessPages(data.pages) : []
      return (
        latest.find((row) => row.access_id === access.access_id) ?? {
          ...access,
          sharing: { ...access.sharing, locked: false },
        }
      )
    },
    [queryClient, invalidateWallet],
  )

  const finish = useCallback(
    async (title: string, access: FinanceAccess, view: AccessView | null) => {
      const after = await refreshed(access, view)
      const exposure = await exposureApi(api)
        .get('user', access.funding_user_id)
        .catch(() => null)
      setPending(null)
      setFailure(null)
      setOutcome({ title, access, after, exposure })
    },
    [api, refreshed],
  )

  const close = useCallback(() => setPending(null), [])
  const closeOutcome = useCallback(() => setOutcome(null), [])
  const start = (access: FinanceAccess, action: Action) => {
    setFailure(null)
    setPending({ access, action })
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <Note tone="neutral">
        Access an agent bought from a merchant, paid once from a person&apos;s allowance. Finance
        can narrow who may call it, unlock it, revoke it for good, or re-run a setup that failed
        after payment.
      </Note>
      {failure && (
        <p role="alert" className="tw:text-destructive">
          {failure}
        </p>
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
          rowActions: canControl
            ? (a) => <RowActions actions={rowActions(a, (action) => start(a, action))} />
            : undefined,
          messages: {
            loading: 'Loading purchased access…',
            empty: 'No agent has bought access from a merchant yet.',
            failed: accesses.error ? loadError(accesses.error) : undefined,
          },
          footer:
            rows && rows.length > 0 ? (
              <div className="tw:flex tw:items-center tw:gap-3 tw:py-3">
                {accesses.hasNextPage ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="small"
                    disabled={accesses.isFetchingNextPage}
                    onClick={() => void accesses.fetchNextPage()}
                  >
                    {accesses.isFetchingNextPage ? 'Loading…' : 'Load more'}
                  </Button>
                ) : (
                  <span className="tw:text-muted-foreground" role="status">
                    All loaded
                  </span>
                )}
                {accesses.isFetchNextPageError && (
                  <span role="alert" className="tw:text-destructive">
                    Failed to load more purchased access: {errorText(accesses.error)}
                  </span>
                )}
              </div>
            ) : undefined,
        }}
      />
      {pending?.action === 'revoke' && (
        <RevokeAccess
          client={client}
          access={pending.access}
          onCancel={close}
          onDone={(view) => finish('Access revoked', pending.access, view)}
        />
      )}
      {pending && pending.action !== 'revoke' && (
        <ConfirmAccessAction
          client={client}
          access={pending.access}
          action={pending.action}
          onCancel={close}
          onDone={(title, view) => finish(title, pending.access, view)}
          onFailed={(text) => {
            setPending(null)
            setFailure(text)
          }}
        />
      )}
      {outcome && (
        <ControlResultDialog
          title={outcome.title}
          before={accessControlState(outcome.access, outcome.access.group_names)}
          after={accessControlState(outcome.after, outcome.access.group_names)}
          exposure={outcome.exposure}
          onClose={closeOutcome}
        />
      )}
    </div>
  )
}
