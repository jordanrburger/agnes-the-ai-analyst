import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { pageOpens } from '../../routeGate'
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
import {
  alreadyShared,
  budgetLine,
  failureText,
  underReview,
  writeMode,
} from '../../features/user-memory/format'
import { PromoteNoteDialog } from '../../features/user-memory/PromoteNoteDialog'
import { QuestionOffersSetting } from '../../features/user-memory/QuestionOffersSetting'
import {
  AddNoteForm,
  MemoryModeChoice,
  StartConversationLink,
} from '../../features/user-memory/MemoryControls'
import {
  ConfirmAction,
  IndexPage,
  IndexSection,
  LoadFailed,
  Note,
  RowActions,
  StateView,
  type RowAction,
  useLookNext,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { autopilotOn } from '../../features/improvement/autopilot'
import { pluralize } from '../../patterns/pluralize'
import { brandNames, useBrand } from '../../brand'
import { brainHomeOn } from '../../features/knowledge/brainHomeSwitch'

const KEY = ['user-memory'] as const

const noAgentText = (brand: string) =>
  `${brand} starts remembering from your next conversation. Come back here afterwards to add notes or turn this off.`

const emptyText = (brand: string) =>
  `Nothing remembered yet. Notes ${brand} suggests in your conversations, and notes you add, appear here.`

export const Route = createFileRoute('/settings/memory')({
  pendingComponent: SettingsPending,
  component: UserMemoriesRoute,
})

type Act = { id: string; action: MemoryAction; content?: string }

function UserMemoriesRoute() {
  const brand = useBrand()
  const lookNext = useLookNext()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => userMemoryApi(api), [api])
  const queryClient = useQueryClient()
  const userId = bootstrap.user.id ?? ''
  const [editing, setEditing] = useState<MemoryRow | null>(null)
  const [deleting, setDeleting] = useState<MemoryRow | null>(null)
  const [promoting, setPromoting] = useState<MemoryRow | null>(null)
  const [terms, setTerms] = useState({ waiting: '', active: '', removed: '' })
  const noteSearch = (key: keyof typeof terms, label: string) => ({
    label,
    placeholder: 'Search notes…',
    value: terms[key],
    onChange: (value: string) => setTerms((current) => ({ ...current, [key]: value })),
    searchText: (r: MemoryRow) => r.content,
  })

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
      if (vars.action === 'withdraw') toast.success('Suggestion withdrawn')
      if (vars.action === 'archive')
        toast.success('Note removed', {
          action: { label: 'Undo', onClick: () => act.mutate({ id: vars.id, action: 'restore' }) },
        })
      return refresh()
    },
    onError: fail,
  })
  const promote = useMutation({
    mutationFn: ({ row, statement }: { row: MemoryRow; statement: string }) =>
      client.act(
        agentId ?? '',
        row.id,
        row.status === 'pending' ? 'suggest' : 'promote',
        statement,
      ),
    onSuccess: (_data, { row }) => {
      setPromoting(null)
      toast.success(
        row.status === 'pending' && autopilotOn()
          ? 'Sent to the Brain. It is checked within a few minutes.'
          : 'Sent to your organization for review',
      )
      return refresh()
    },
  })
  const add = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (content: string) => client.add(agentId ?? '', content),
    onSuccess: refresh,
    onError: fail,
  })
  const remove = useMutation({
    meta: { success: 'Note deleted.' },
    mutationFn: (id: string) => client.remove(agentId ?? '', id),
    onSuccess: () => {
      setDeleting(null)
      return refresh()
    },
    onError: fail,
  })
  const setMode = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (mode: WriteMode) => client.setMode(agentId ?? '', mode),
    onSuccess: (_agent, mode) =>
      queryClient.setQueryData<AgentRow | null>([...KEY, 'agent', userId], (prev) =>
        prev ? { ...prev, memory_write_mode: mode } : prev,
      ),
    onError: fail,
  })

  const all = notes.data?.rows ?? []
  const canSuggest = notes.data?.canSuggest === true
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
    const suggest: RowAction = {
      label: 'Suggest for everyone',
      disabled: busy,
      onClick: () => {
        promote.reset()
        setPromoting(row)
      },
    }
    if (row.status === 'pending')
      return [
        { label: 'Save', tone: 'primary', disabled: busy, onClick: run('approve') },
        ...(canSuggest && row.origin !== 'observed' && !row.replaces_id ? [suggest] : []),
        { label: 'Dismiss', disabled: busy, onClick: run('archive') },
      ]
    if (row.status === 'active')
      return [
        { label: 'Edit', disabled: busy, onClick: () => setEditing(row) },
        ...(underReview(row)
          ? [{ label: 'Withdraw suggestion', disabled: busy, onClick: run('withdraw') }]
          : canSuggest && !alreadyShared(row)
            ? [suggest]
            : []),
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
    <LoadFailed what="your memory settings" query={agent} />
  ) : !agent.data ? (
    <StateView state="empty" message={noAgentText(brand.full)} action={<StartConversationLink />} />
  ) : (
    <div className="section-stack">
      <SectionCard id="remember" title="Remember things about me">
        <MemoryModeChoice
          mode={writeMode(agent.data.memory_write_mode)}
          saving={setMode.isPending}
          onModeChange={(mode) => setMode.mutate(mode)}
        />
      </SectionCard>
      <QuestionOffersSetting client={client} />
      {pending.length > 0 && (
        <SectionCard id="waiting" title="Waiting for you" meta={String(pending.length)}>
          <IndexSection
            title="Waiting for you"
            headless
            search={noteSearch('waiting', 'Search notes waiting for you')}
            query={slice(pending)}
            body={body('Nothing is waiting for you.')}
          />
        </SectionCard>
      )}
      <SectionCard
        id="notes"
        title="My notes"
        meta={active.length > 0 ? pluralize(active.length, 'note', 'notes') : undefined}
      >
        <div className="tw:flex tw:flex-col tw:gap-6">
          <AddNoteForm adding={add.isPending} onAdd={(content) => add.mutateAsync(content)} />
          <IndexSection
            title="Active"
            headless
            search={noteSearch('active', 'Search active notes')}
            query={slice(active)}
            empty={
              <StateView
                state="empty"
                message={all.length === 0 ? emptyText(brand.full) : 'No active notes.'}
              />
            }
            body={{
              ...body(all.length === 0 ? emptyText(brand.full) : 'No active notes.'),
              footer: active.length > 0 ? <BudgetLine text={budgetLine(active)} /> : undefined,
            }}
          />
        </div>
      </SectionCard>
      {archived.length > 0 && (
        <SectionCard
          id="removed"
          title="Removed"
          meta={pluralize(archived.length, 'note', 'notes')}
          collapsible="closed"
        >
          <IndexSection
            title="Removed"
            headless
            search={noteSearch('removed', 'Search removed notes')}
            query={slice(archived)}
            body={body('Nothing removed.')}
          />
        </SectionCard>
      )}
    </div>
  )

  const overBudget = active.some((r) => r.in_budget === false)

  return (
    <IndexPage
      nav={settingsNav(bootstrap, 'memory')}
      secondaryAction={
        pageOpens(bootstrap, '/memory/items') && !brainHomeOn(bootstrap)
          ? { label: 'Company memory I get', href: '/memory/items' }
          : undefined
      }
      header={{
        eyebrow: lookNext ? undefined : 'Settings',
        title: 'My memory',
        subtitle: `Notes ${brandNames(bootstrap.instance).short} uses at the start of every conversation. Only you can see them.`,
      }}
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
      {promoting && agentId && (
        <PromoteNoteDialog
          noteId={promoting.id}
          noteText={promoting.content}
          leavesNotes={promoting.status === 'pending'}
          loadDraft={() => client.draft(agentId, promoting.id)}
          busy={promote.isPending}
          error={promote.isError ? failureText(promote.error) : undefined}
          onCancel={() => setPromoting(null)}
          onSubmit={(statement) => promote.mutate({ row: promoting, statement })}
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
