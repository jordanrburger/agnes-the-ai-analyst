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
} from '../../features/admin-issue-connectors/api'
import { connectorColumns, pausedReason } from '../../features/admin-issue-connectors/columns'
import {
  CreateConnectorDialog,
  EditConnectorDialog,
  RotateTokenDialog,
  TokenShownOnce,
} from '../../features/admin-issue-connectors/dialogs'
import { brandNames } from '../../brand'
import { ConfirmAction, IndexPage } from '../../patterns'
import { termParams, useUrlSearchTerm } from '../../patterns/listState'

export const Route = createFileRoute('/admin/issues_/connectors')({
  validateSearch: (raw: Record<string, unknown>): { q?: string } => termParams(raw, ['q']),
  component: AdminIssueConnectorsRoute,
})

function AdminIssueConnectorsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const accountsV2 = bootstrap.flags?.guards.service_accounts_v2 === true
  const activateHint = accountsV2
    ? 'Activate it from Open service account in the row’s menu.'
    : 'Activate it in People, under Service accounts.'
  const columns = useMemo(() => connectorColumns(activateHint), [activateHint])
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
    mutationFn: client.create,
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (result) => {
      setCreating(false)
      setShown(result)
      return refresh()
    },
  })
  const save = useMutation({
    mutationFn: ({ id, changes }: { id: string; changes: ConnectorChanges }) =>
      client.update(id, changes),
    meta: { success: 'Issue Connector saved.', errorShownInline: true },
    onSuccess: () => {
      setEditing(null)
      return refresh()
    },
  })
  const rotate = useMutation({
    mutationFn: ({ id, days }: { id: string; days: number | null }) => client.rotate(id, days),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (result) => {
      setRotating(null)
      setShown(result)
      return refresh()
    },
  })
  const resume = useMutation({
    mutationFn: client.resumeFiling,
    meta: { success: 'Filing resumed.' },
    onSuccess: refresh,
  })
  const resync = useMutation({
    mutationFn: client.resync,
    meta: { success: 'It catches up the next time it reads its feed.', errorShownInline: true },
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
    resume.reset()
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
        eyebrow: `${brandNames(bootstrap.instance).full} Content`,
        title: 'Issue Connectors',
        subtitle:
          'Each Issue Connector carries issue reports to and from a chat or ticketing tool, with a token of its own.',
      }}
      primaryAction={{ label: 'New Issue Connector', onClick: openCreate }}
      query={connectors}
      search={{
        label: 'Search Issue Connectors',
        placeholder: 'Name or email domain…',
        value: term,
        onChange: setTerm,
        searchText: (row) => [row.name, ...row.match_email_domains],
      }}
      body={{
        columns,
        rowKey: (row) => row.id,
        pinnedActions: true,
        onRowActivate: openEdit,
        rowActions: {
          label: (row) => `Actions for ${row.name}`,
          menu: (row) => [
            { label: 'Edit…', onSelect: () => openEdit(row) },
            {
              label: 'Rotate token…',
              disabled: !row.service_account_active,
              disabledReason: `Its service account is deactivated, so a new token would not work. ${activateHint}`,
              onSelect: () => openRotate(row),
            },
            ...(row.filing_paused_at
              ? [
                  {
                    label: 'Resume filing',
                    description: pausedReason(row),
                    onSelect: () => resume.mutate(row.id),
                  },
                ]
              : []),
            { label: 'Resync…', onSelect: () => openResync(row) },
            ...(accountsV2
              ? [
                  {
                    label: 'Open service account',
                    href: `/admin/service-accounts/${encodeURIComponent(row.service_account_id)}`,
                    separator: true,
                  },
                ]
              : []),
          ],
        },
        messages: {
          loading: 'Loading Issue Connectors…',
          empty: {
            title: 'No Issue Connectors yet',
            message:
              'Create one to carry issue reports to a chat or ticketing tool. Its token is shown once.',
          },
          nothingFound: 'No Issue Connector matches this search.',
          failed:
            'Couldn’t load the Issue Connectors. Try again; if it keeps failing, the server log says why.',
        },
      }}
    >
      <CreateConnectorDialog
        open={creating}
        busy={create.isPending}
        problems={connectorProblems(create.error)}
        onEdit={() => {
          if (create.error) create.reset()
        }}
        onCancel={() => setCreating(false)}
        onCreate={(body) => create.mutate(body)}
      />
      <EditConnectorDialog
        connector={editing}
        triage={bootstrap.issue_triage === true}
        activateHint={activateHint}
        busy={save.isPending}
        problems={connectorProblems(save.error)}
        onEdit={() => {
          if (save.error) save.reset()
        }}
        resumed={resume.isSuccess && resume.variables === editing?.id}
        onCancel={() => setEditing(null)}
        onSave={(row, changes) => save.mutate({ id: row.id, changes })}
        onResume={(row) => resume.mutate(row.id)}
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
        title={`Resync ${resyncing?.name ?? ''}?`}
        body={
          resyncing && (!resyncing.enabled || !resyncing.service_account_active)
            ? 'It reads its feed over from the start once it runs again, then catches up each report’s thread. Nothing is lost.'
            : 'It reads its feed over from the start and catches up each report’s thread. Nothing is lost.'
        }
        confirmLabel="Resync"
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
