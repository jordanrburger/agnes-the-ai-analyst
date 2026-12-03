import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import {
  CONNECTORS_KEY,
  connectorErrorText,
  connectorProblems,
  issueConnectorsApi,
  type ConnectorChanges,
  type ConnectorWithToken,
  type IssueConnector,
  type NewConnector,
} from '../../features/admin-issue-connectors/api'
import { CONNECTOR_COLUMNS } from '../../features/admin-issue-connectors/columns'
import {
  CreateConnectorDialog,
  EditConnectorDialog,
  RotateTokenDialog,
  TokenShownOnce,
} from '../../features/admin-issue-connectors/dialogs'
import { ConfirmAction, IndexPage } from '../../patterns'
import { termParams, useUrlSearchTerm } from '../../patterns/listState'

export const Route = createFileRoute('/admin/issues_/connectors')({
  validateSearch: (raw: Record<string, unknown>): { q?: string } => termParams(raw, ['q']),
  component: AdminIssueConnectorsRoute,
})

function AdminIssueConnectorsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => issueConnectorsApi(api), [api])
  const queryClient = useQueryClient()
  const { term, setTerm } = useUrlSearchTerm()
  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState<IssueConnector | null>(null)
  const [rotating, setRotating] = useState<IssueConnector | null>(null)
  const [resyncing, setResyncing] = useState<IssueConnector | null>(null)
  const [shown, setShown] = useState<ConnectorWithToken | null>(null)

  const connectors = useQuery({ queryKey: CONNECTORS_KEY, queryFn: client.list })
  const refresh = () => queryClient.invalidateQueries({ queryKey: CONNECTORS_KEY })

  const create = useMutation({
    mutationFn: (body: NewConnector) => client.create(body),
    meta: { success: { inPlace: true } },
    onSuccess: (result) => {
      setCreating(false)
      setShown(result)
      return refresh()
    },
  })
  const save = useMutation({
    mutationFn: ({ id, changes }: { id: string; changes: ConnectorChanges }) =>
      client.update(id, changes),
    meta: { success: 'Connector saved.' },
    onSuccess: () => {
      setEditing(null)
      return refresh()
    },
  })
  const rotate = useMutation({
    mutationFn: ({ id, days }: { id: string; days: number | null }) => client.rotate(id, days),
    meta: { success: { inPlace: true } },
    onSuccess: (result) => {
      setRotating(null)
      setShown(result)
      return refresh()
    },
  })
  const resume = useMutation({
    mutationFn: (id: string) => client.resumeFiling(id),
    meta: { success: 'Filing resumed.' },
    onSuccess: refresh,
  })
  const resync = useMutation({
    mutationFn: (id: string) => client.resync(id),
    meta: { success: 'The connector catches up on its next feed read.' },
    onSuccess: () => {
      setResyncing(null)
      return refresh()
    },
  })

  const openCreate = () => {
    create.reset()
    setCreating(true)
  }
  const openEdit = (row: IssueConnector) => {
    save.reset()
    setEditing(row)
  }
  const openRotate = (row: IssueConnector) => {
    rotate.reset()
    setRotating(row)
  }
  const openResync = (row: IssueConnector) => {
    resync.reset()
    setResyncing(row)
  }

  return (
    <IndexPage
      header={{
        title: 'Issue Connectors',
        subtitle:
          'Each connector carries issue reports to and from a chat or ticketing tool, with a token of its own.',
      }}
      primaryAction={{ label: 'New connector', onClick: openCreate }}
      query={{
        data: connectors.data,
        isPending: connectors.isPending,
        isError: connectors.isError,
        error: connectors.error,
        refetch: () => connectors.refetch(),
      }}
      search={{
        label: 'Search connectors',
        placeholder: 'Name or email domain…',
        value: term,
        onChange: setTerm,
        searchText: (row) => [row.name, ...row.match_email_domains],
      }}
      body={{
        columns: CONNECTOR_COLUMNS,
        rowKey: (row) => row.id,
        onRowActivate: openEdit,
        rowActions: {
          label: (row) => `Actions for ${row.name}`,
          menu: (row) => [
            { label: 'Edit…', onSelect: () => openEdit(row) },
            {
              label: 'Rotate token…',
              disabled: !row.service_account_active,
              disabledReason:
                'Its service account is deactivated, so a new token would not work. Activate the account first.',
              onSelect: () => openRotate(row),
            },
            ...(row.filing_paused_at
              ? [{ label: 'Resume filing', onSelect: () => resume.mutate(row.id) }]
              : []),
            { label: 'Resync feed…', onSelect: () => openResync(row) },
            {
              label: 'Open service account',
              href: `/admin/service-accounts/${encodeURIComponent(row.service_account_id)}`,
              separator: true,
            },
          ],
        },
        messages: {
          loading: 'Loading connectors…',
          empty: {
            title: 'No Issue Connectors yet',
            message:
              'Create one to carry issue reports to a chat or ticketing tool. Its token is shown once.',
          },
          nothingFound: 'No connector matches this search.',
          failed: connectors.error
            ? 'Couldn’t load the connectors: ' + connectorErrorText(connectors.error)
            : undefined,
        },
      }}
    >
      <CreateConnectorDialog
        open={creating}
        busy={create.isPending}
        problems={connectorProblems(create.error)}
        onCancel={() => setCreating(false)}
        onCreate={(body) => create.mutate(body)}
      />
      <EditConnectorDialog
        connector={editing}
        triage={bootstrap.issue_triage === true}
        busy={save.isPending}
        problems={connectorProblems(save.error)}
        onCancel={() => setEditing(null)}
        onSave={(row, changes) => save.mutate({ id: row.id, changes })}
      />
      <RotateTokenDialog
        connector={rotating}
        busy={rotate.isPending}
        error={rotate.error ? connectorErrorText(rotate.error) : undefined}
        onCancel={() => setRotating(null)}
        onRotate={(row, days) => rotate.mutate({ id: row.id, days })}
      />
      <ConfirmAction
        open={resyncing !== null}
        title={`Resync the feed of ${resyncing?.name ?? ''}?`}
        body="Its next feed read starts over and it catches up from its links. Nothing is lost."
        confirmLabel="Resync feed"
        busyLabel="Resyncing…"
        busy={resync.isPending}
        tone="primary"
        error={resync.error ? connectorErrorText(resync.error) : undefined}
        onCancel={() => setResyncing(null)}
        onConfirm={() => resyncing && resync.mutate(resyncing.id)}
      />
      {shown && <TokenShownOnce result={shown} onClose={() => setShown(null)} />}
    </IndexPage>
  )
}
