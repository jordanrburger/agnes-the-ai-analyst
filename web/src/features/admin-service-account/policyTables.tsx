import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  ConfirmAction,
  DialogShell,
  IndexSection,
  ResourcePicker,
  StateView,
  Timestamp,
  ResourceName,
  type DetailSection,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { toast } from '../../patterns/toast'
import { adminTablesApi } from '../admin-tables/api'
import { policyEligible } from '../admin-tables/model'
import { serviceAccountApi } from './api'
import type { PolicyTableAllowance, ServiceAccountDetail } from './types'

function policyTableRefusal(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = error.detail
    const code = detail && typeof detail === 'object' && 'code' in detail ? detail.code : error.code
    if (code === 'access_policy_writer_conflict')
      return 'Another service account writes this table’s access policy. Remove the table from that account before adding it here.'
    if (code === 'access_policy_writer_inactive')
      return 'This service account is deactivated. Activate it before adding a table.'
    if (code === 'access_policy_table_ineligible')
      return 'This table is distributed to analysts. Make it server only on Tables before allowing access policy writes.'
    if (error.status === 403)
      return 'You no longer have permission to manage these tables. Ask an admin to check your access.'
    if (error.status === 404)
      return 'The table or service account no longer exists. Reload this page to see the current state.'
    if (error.status === 501) return 'Access policy tables require Postgres on this instance.'
  }
  return 'Could not update access policy tables. Try again.'
}

export function usePolicyTables({
  api,
  serviceAccountId,
  account,
  enabled,
  jobsEnabled,
  onEditJobRights,
}: {
  api: ApiClient
  serviceAccountId: string
  account: ServiceAccountDetail | undefined
  enabled: boolean
  jobsEnabled: boolean
  onEditJobRights: () => void
}) {
  const client = useMemo(() => serviceAccountApi(api), [api])
  const tables = useMemo(() => adminTablesApi(api), [api])
  const queryClient = useQueryClient()
  const { term, setTerm } = useUrlSearchTerm('policy-tables')
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<PolicyTableAllowance | null>(null)
  const [removeError, setRemoveError] = useState<string | undefined>()
  const key = ['admin-service-account', serviceAccountId, 'policy-tables'] as const
  const query = useQuery({
    queryKey: key,
    queryFn: () => client.policyTables(serviceAccountId),
    enabled: enabled && account !== undefined,
  })
  const registry = useQuery({
    queryKey: ['admin-tables', 'registry'],
    queryFn: tables.registry,
    enabled: adding,
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: key })
  const add = useMutation({
    mutationFn: async (tableId: string) => {
      try {
        return await client.allowPolicyTable(serviceAccountId, tableId)
      } catch (error) {
        throw new Error(policyTableRefusal(error), { cause: error })
      }
    },
    onSuccess: () => {
      toast('Table allowed for access policy writes', 'success')
      return refresh()
    },
    meta: { errorShownInline: true },
  })
  const remove = useMutation({
    mutationFn: (row: PolicyTableAllowance) =>
      client.removePolicyTable(serviceAccountId, row.table_id),
    onMutate: () => setRemoveError(undefined),
    onSuccess: () => {
      setRemoving(null)
      toast('Access policy writes removed for this table', 'success')
      return refresh()
    },
    onError: (error) => setRemoveError(policyTableRefusal(error)),
  })
  const writingEnabled = account?.job_scopes?.includes('write:access-policies') === true
  const section: DetailSection = {
    id: 'policy-tables',
    title: 'Access policy tables',
    description: [
      'Tables whose access policies this account’s jobs may replace. This does not grant read access to their data.',
      writingEnabled
        ? 'The Write access policies job right is enabled.'
        : jobsEnabled
          ? 'Enable the Write access policies job right before jobs can write these policies.'
          : 'The Write access policies job right is required. Enable app jobs in Server config before setting job rights.',
      'Added tables apply to the next job run. Removing a table stops further writes immediately.',
      account?.active === false ? 'Activate this account before adding tables.' : '',
    ]
      .filter(Boolean)
      .join(' '),
    actions: (
      <>
        {!writingEnabled && jobsEnabled && (
          <Button variant="secondary" size="small" onClick={onEditJobRights}>
            Edit job rights
          </Button>
        )}
        <Button
          variant="secondary"
          size="small"
          disabled={query.isPending || remove.isPending}
          disabledReason={
            !account?.active
              ? 'Activate this account before adding tables.'
              : query.isError
                ? 'Reload the table list before adding a table.'
                : undefined
          }
          onClick={() => setAdding(true)}
        >
          Add table
        </Button>
      </>
    ),
    body: (
      <IndexSection
        headless
        title="Access policy tables"
        query={query}
        search={{
          label: 'Search access policy tables',
          value: term,
          onChange: setTerm,
          searchText: (row) => [row.table_id, row.table_name],
        }}
        empty={
          <StateView
            state="empty"
            message="No tables allowed yet. Add a table to let this account’s jobs write its access policy."
          />
        }
        nothingFound="No access policy tables match this search."
        body={{
          columns: [
            {
              id: 'table',
              header: 'Table',
              cell: (row) => (
                <ResourceName
                  title={row.table_name || row.table_id}
                  meta={row.table_name !== row.table_id ? row.table_id : undefined}
                />
              ),
            },
            {
              id: 'since',
              header: 'Allowed since',
              cell: (row) => <Timestamp value={row.granted_at} />,
            },
          ],
          rowKey: (row) => row.table_id,
          messages: {
            loading: 'Loading access policy tables…',
            empty: 'No access policy tables',
            failed:
              query.error instanceof ApiError && query.error.status === 501
                ? 'Access policy tables require Postgres on this instance.'
                : 'Could not load access policy tables. Try again.',
          },
          rowActions: {
            label: (row) => `Actions for ${row.table_name || row.table_id}`,
            menu: (row) => [
              {
                label: 'Remove',
                danger: true,
                disabled: remove.isPending,
                onSelect: () => {
                  setRemoveError(undefined)
                  setRemoving(row)
                },
              },
            ],
          },
        }}
      />
    ),
  }
  return {
    section,
    dialogs: (
      <>
        {adding && (registry.isPending || registry.isError) ? (
          <DialogShell
            open
            title="Add an access policy table"
            onDismiss={() => setAdding(false)}
            actions={
              <Button variant="invisible" onClick={() => setAdding(false)}>
                Cancel
              </Button>
            }
          >
            <StateView
              state={registry.isError ? 'failed' : 'loading'}
              message={registry.isError ? 'Could not load tables. Try again.' : 'Loading tables…'}
              action={
                registry.isError ? (
                  <Button variant="secondary" onClick={() => void registry.refetch()}>
                    Try again
                  </Button>
                ) : undefined
              }
            />
          </DialogShell>
        ) : (
          <ResourcePicker
            open={adding}
            title="Add an access policy table"
            source={`policy-tables-${serviceAccountId}`}
            single
            noun={{ one: 'table', other: 'tables' }}
            kinds={[
              {
                key: 'table',
                label: 'Tables',
                glyph: 'table',
                items: (registry.data ?? []).filter(policyEligible).map((row) => ({
                  id: row.id,
                  kind: 'table',
                  name: row.name || row.id,
                  meta: row.id,
                })),
              },
            ]}
            unavailable={(item) =>
              query.data?.some((row) => row.table_id === item.id)
                ? 'Already allowed for this account'
                : null
            }
            lead="Choose a remote or server-only table. New job runs can write its access policy when the Write access policies job right is enabled. This does not grant read access."
            empty="No eligible tables. On Tables, make a table server only before adding it here."
            submitLabel={() => 'Add table'}
            busyLabel="Adding…"
            onSubmit={async (chosen) => {
              if (chosen[0]) await add.mutateAsync(chosen[0].id)
            }}
            onDismiss={() => setAdding(false)}
          />
        )}
        <ConfirmAction
          open={removing !== null}
          title={
            removing
              ? `Remove access policy writes for ${removing.table_name || removing.table_id}?`
              : ''
          }
          body="This account’s running jobs immediately lose the right to write this table’s access policy. The current policy stays in place. Adding the table again applies only to new job runs."
          confirmLabel="Remove"
          busyLabel="Removing…"
          busy={remove.isPending}
          error={removeError}
          onCancel={() => {
            if (!remove.isPending) setRemoving(null)
          }}
          onConfirm={() => {
            if (removing) remove.mutate(removing)
          }}
        />
      </>
    ),
  }
}
