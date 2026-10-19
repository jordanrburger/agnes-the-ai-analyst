import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { toast } from '../../patterns/toast'
import { settingsNav, SettingsPending } from '../../features/settings/nav'
import {
  userMemoryApi,
  type AgentRow,
  type MemoryAction,
  type MemoryRow,
  type WriteMode,
} from '../../features/user-memory/api'
import { BudgetLine, noteColumns } from '../../features/user-memory/columns'
import { EditNoteDialog } from '../../features/user-memory/EditNoteDialog'
import { budgetLine, failureText, writeMode } from '../../features/user-memory/format'
import { MemoryControls, StartConversationLink } from '../../features/user-memory/MemoryControls'
import {
  ConfirmAction,
  IndexPage,
  IndexSection,
  Note,
  RowActions,
  StateView,
  type RowAction,
} from '../../patterns'

const KEY = ['user-memory'] as const

const NO_AGENT_TEXT =
  'Agnes starts remembering after your first conversation. Come back here afterwards to add notes or turn this off.'

const EMPTY_TEXT =
  'Nothing remembered yet. Notes Agnes suggests in your conversations, and notes you add, appear here.'

export const Route = createFileRoute('/settings/memory')({
  pendingComponent: SettingsPending,
  component: UserMemoriesRoute,
})

type Act = { id: string; action: MemoryAction; content?: string }

function UserMemoriesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => userMemoryApi(api), [api])
  const queryClient = useQueryClient()
  const userId = bootstrap.user.id ?? ''
  const [editing, setEditing] = useState<MemoryRow | null>(null)
  const [deleting, setDeleting] = useState<MemoryRow | null>(null)

  const agent = useQuery({
    queryKey: [...KEY, 'agent', userId],
    queryFn: () => client.defaultAgent(userId),
  })
  const agentId = agent.data?.id
  const notes = useQuery({
    queryKey: [...KEY, 'notes', agentId],
    queryFn: () => client.list(agentId ?? ''),
    enabled: agentId !== undefined,
  })

  const refresh = () => queryClient.invalidateQueries({ queryKey: [...KEY, 'notes'] })
  const fail = (e: Error) => toast(failureText(e), 'error')

  const act = useMutation({
    mutationFn: ({ id, action, content }: Act) => client.act(agentId ?? '', id, action, content),
    onSuccess: (_row, vars) => {
      if (vars.action === 'edit') setEditing(null)
      return refresh()
    },
    onError: fail,
  })
  const add = useMutation({
    mutationFn: (content: string) => client.add(agentId ?? '', content),
    onSuccess: refresh,
    onError: fail,
  })
  const remove = useMutation({
    mutationFn: (id: string) => client.remove(agentId ?? '', id),
    onSuccess: () => {
      setDeleting(null)
      return refresh()
    },
    onError: fail,
  })
  const setMode = useMutation({
    mutationFn: (mode: WriteMode) => client.setMode(agentId ?? '', mode),
    onSuccess: (_agent, mode) =>
      queryClient.setQueryData<AgentRow | null>([...KEY, 'agent', userId], (prev) =>
        prev ? { ...prev, memory_write_mode: mode } : prev,
      ),
    onError: fail,
  })

  const all = notes.data ?? []
  const pending = all.filter((r) => r.status === 'pending')
  const active = all.filter((r) => r.status === 'active')
  const archived = all.filter((r) => r.status === 'archived')
  const columns = noteColumns(all)
  const busy = act.isPending || remove.isPending

  const slice = (rows: MemoryRow[]) => ({
    data: notes.data === undefined ? undefined : rows,
    isPending: notes.isPending,
    isError: notes.isError,
    error: notes.error,
  })
  const messages = {
    loading: 'Loading notes…',
    failed: notes.error ? 'Failed to load notes: ' + failureText(notes.error) : undefined,
  }

  const actionsFor = (row: MemoryRow): RowAction[] => {
    const run = (action: MemoryAction) => () => act.mutate({ id: row.id, action })
    if (row.status === 'pending')
      return [
        { label: 'Save', tone: 'primary', disabled: busy, onClick: run('approve') },
        { label: 'Dismiss', disabled: busy, onClick: run('archive') },
      ]
    if (row.status === 'active')
      return [
        { label: 'Edit', disabled: busy, onClick: () => setEditing(row) },
        { label: 'Remove', disabled: busy, onClick: run('archive') },
      ]
    return [
      { label: 'Restore', disabled: busy, onClick: run('restore') },
      { label: 'Delete for good', tone: 'danger', disabled: busy, onClick: () => setDeleting(row) },
    ]
  }
  const body = (empty: string) => ({
    columns,
    rowKey: (r: MemoryRow) => r.id,
    rowActions: (r: MemoryRow) => <RowActions actions={actionsFor(r)} />,
    messages: { ...messages, empty },
  })

  const sections = agent.isPending ? (
    <StateView state="loading" message="Loading…" />
  ) : agent.isError ? (
    <StateView state="failed" message={'Failed to load: ' + failureText(agent.error)} />
  ) : !agent.data ? (
    <StateView state="empty" message={NO_AGENT_TEXT} action={<StartConversationLink />} />
  ) : (
    <>
      {pending.length > 0 && (
        <IndexSection
          title="Waiting for you"
          meta={String(pending.length)}
          query={slice(pending)}
          body={body('Nothing is waiting for you.')}
        />
      )}
      <IndexSection
        title="Active"
        query={slice(active)}
        body={{
          ...body(all.length === 0 ? EMPTY_TEXT : 'No active notes.'),
          footer: active.length > 0 ? <BudgetLine text={budgetLine(active)} /> : undefined,
        }}
      />
      {archived.length > 0 && (
        <IndexSection title="Removed" query={slice(archived)} body={body('Nothing removed.')} />
      )}
    </>
  )

  const overBudget = active.some((r) => r.in_budget === false)

  return (
    <IndexPage
      nav={settingsNav(bootstrap, 'memory')}
      header={{
        eyebrow: 'Settings',
        title: 'Memory',
        subtitle:
          'What Agnes remembers about you. Notes are used at the start of every conversation, and only you can see them.',
      }}
      intro={
        agent.data ? (
          <MemoryControls
            mode={writeMode(agent.data.memory_write_mode)}
            savingSetting={setMode.isPending}
            onModeChange={(mode) => setMode.mutate(mode)}
            adding={add.isPending}
            onAdd={(content) => add.mutateAsync(content)}
          />
        ) : undefined
      }
      notice={
        overBudget ? (
          <Note tone="warn">Some notes are over the limit and are not loaded.</Note>
        ) : undefined
      }
      sections={sections}
    >
      {editing && (
        <EditNoteDialog
          initial={editing.content}
          busy={act.isPending}
          onCancel={() => setEditing(null)}
          onSave={(content) => act.mutate({ id: editing.id, action: 'edit', content })}
        />
      )}
      {deleting && (
        <ConfirmAction
          open
          title="Delete this note for good?"
          body="It is removed for good and cannot be restored."
          confirmLabel="Delete"
          busyLabel="Deleting…"
          busy={remove.isPending}
          onCancel={() => setDeleting(null)}
          onConfirm={() => remove.mutate(deleting.id)}
        />
      )}
    </IndexPage>
  )
}
