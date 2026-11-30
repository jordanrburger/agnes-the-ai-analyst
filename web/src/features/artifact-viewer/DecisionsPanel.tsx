import { Button, Checkbox, FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import { ChevronDownIcon, SparklesIcon } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import {
  AppLink,
  ConfirmAction,
  DialogShell,
  FactList,
  ListRow,
  OverflowMenu,
  SettingGroup,
  SidePanelSection,
  StateView,
  StatusMark,
  relativeAgo,
  type OverflowMenuItem,
} from '../../patterns'
import { ProseInline } from '../../patterns/ProseView'
import { toast } from '../../patterns/toast'
import { humanError, placeErrors } from '../../api/errorMessages'
import { originallyLabel } from '../artifact-detail/comments'
import { pluralize } from '../../patterns/pluralize'

type Decision = components['schemas']['app__api__artifact_decisions__DecisionOut']
type Draft = components['schemas']['DecisionDraft']
type Outcome = Decision['outcome']

interface ThreadOption {
  id: string
  label: string
}

export interface DecisionsContext {
  api: ApiClient
  id: string
  canWrite: boolean
  aiAvailable: boolean
  versions: number[]
  head: number | null
  pages?: Readonly<Record<string, string>>
}

const NONE = 'none'

const WHOLE = 'whole'

export const AI_OFF_REASON = 'No AI model is set up. Ask an admin to add one in the AI settings.'

export function AiOff({ label }: { label: string }) {
  return (
    <Button variant="invisible" size="small" disabledReason={AI_OFF_REASON}>
      <SparklesIcon aria-hidden size={14} />
      {label}
    </Button>
  )
}

const OUTCOMES: { value: Outcome; label: string }[] = [
  { value: 'accepted', label: 'Accepted' },
  { value: 'rejected', label: 'Rejected' },
  { value: 'deferred', label: 'Deferred' },
]

function message(error: unknown, fallback: string): string {
  const detail = (error as { detail?: unknown } | undefined)?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') {
    const d = detail as { message?: string; hint?: string }
    if (d.message) return d.hint ? `${d.message} (${d.hint})` : d.message
  }
  return fallback
}

const keys = (id: string) => ({
  list: ['artifact-viewer', id, 'decisions'] as const,
  threads: ['artifact-viewer', id, 'decision-threads'] as const,
})

function decisionsApi(api: ApiClient, id: string) {
  const path = { artifact_id: id }
  const call = async <T,>(
    run: Promise<{ data?: unknown; error?: unknown; response: Response }>,
    fallback: string,
  ) => {
    const { data, error, response } = await run
    if (error || !response.ok) throw new Error(message(error, fallback))
    return data as T
  }
  return {
    list: () =>
      call<{ data: Decision[]; may_manage: boolean }>(
        api.GET('/api/artifacts/{artifact_id}/decisions', { params: { path } } as never),
        'Decisions couldn’t be loaded.',
      ),
    save: (body: Record<string, unknown>, decisionId?: string) =>
      decisionId
        ? call(
            api.PATCH('/api/artifacts/{artifact_id}/decisions/{decision_id}', {
              params: { path: { ...path, decision_id: decisionId } },
              body,
            } as never),
            'Could not save the decision',
          )
        : call(
            api.POST('/api/artifacts/{artifact_id}/decisions', { params: { path }, body } as never),
            'Could not save the decision',
          ),
    remove: (decisionId: string) =>
      call(
        api.DELETE('/api/artifacts/{artifact_id}/decisions/{decision_id}', {
          params: { path: { ...path, decision_id: decisionId } },
        } as never),
        'Could not delete the decision',
      ),
    suggest: (n: number) =>
      call<{ version: number; drafts: Draft[] }>(
        api.POST('/api/artifacts/{artifact_id}/versions/{number}/decision-suggestions', {
          params: { path: { ...path, number: n } },
          body: {},
        } as never),
        'Could not get suggestions',
      ),
    threads: async (): Promise<ThreadOption[]> => {
      const body = await call<{
        data?: {
          id: string
          title?: string | null
          body?: string | null
          selector?: { exact?: string } | null
          version_number?: number | null
          status?: string | null
          addressed_in_version?: number | null
        }[]
      }>(
        api.GET('/api/artifacts/{artifact_id}/comments', { params: { path } } as never),
        'Comments couldn’t be loaded.',
      )
      return (body.data ?? []).map((t) => {
        const text = (t.title || t.selector?.exact || t.body || '').trim().slice(0, 80)
        const status =
          t.status === 'addressed' ? `addressed in v${t.addressed_in_version}` : (t.status ?? '')
        return {
          id: t.id,
          label: `${text || 'Comment'} — v${t.version_number ?? '?'}, ${status}`,
        }
      })
    },
  }
}

function OutcomeMark({ d }: { d: Decision | Draft }) {
  if (d.outcome === 'rejected') return <StatusMark tone="stopped" label="Rejected" compact />
  if (d.outcome === 'deferred') return <StatusMark tone="paused" label="Deferred" compact />
  return null
}

interface FormValues {
  title: string
  outcome: Outcome
  decided_by_name: string
  decided_at: string
  version_number: string
  statement: string
  rationale: string
  supersedes_id: string
  source_thread_ids: string[]
  page_id: string
}

function blank(head: number | null): FormValues {
  return {
    title: '',
    outcome: 'accepted',
    decided_by_name: '',
    decided_at: '',
    version_number: head ? String(head) : '',
    statement: '',
    rationale: '',
    supersedes_id: '',
    source_thread_ids: [],
    page_id: '',
  }
}

function fromDecision(d: Decision): FormValues {
  return {
    title: d.title,
    outcome: d.outcome,
    decided_by_name: d.decided_by_name ?? '',
    decided_at: d.decided_at ? d.decided_at.slice(0, 10) : '',
    version_number: d.version_number ? String(d.version_number) : '',
    statement: d.statement,
    rationale: d.rationale,
    supersedes_id: d.supersedes_id ?? '',
    source_thread_ids: d.source_threads.map((s) => s.id ?? '').filter(Boolean),
    page_id:
      d.page_id === null || d.page_id === undefined ? WHOLE : d.page_id === 'home' ? '' : d.page_id,
  }
}

export function DecisionsBody({ ctx }: { ctx: DecisionsContext }) {
  const client = decisionsApi(ctx.api, ctx.id)
  const k = keys(ctx.id)
  const queryClient = useQueryClient()
  const list = useQuery({ queryKey: k.list, queryFn: client.list })
  const [open, setOpen] = useState<string | null>(null)
  const [editing, setEditing] = useState<{ id?: string; values: FormValues } | null>(null)
  const [deleting, setDeleting] = useState<Decision | null>(null)
  const [suggestFrom, setSuggestFrom] = useState(String(ctx.head ?? ctx.versions[0] ?? ''))
  const [drafts, setDrafts] = useState<{ version: number; drafts: Draft[] } | null>(null)
  const refresh = () => queryClient.invalidateQueries({ queryKey: k.list })
  const remove = useMutation({
    mutationFn: (d: Decision) => client.remove(d.id),
    meta: { errorShownInline: true },
    onSuccess: () => {
      toast.success('Decision deleted')
      setDeleting(null)
      void refresh()
    },
  })
  const suggest = useMutation({
    mutationFn: (n: number) => client.suggest(n),
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: (r) => setDrafts(r),
    onError: (e) => toast.error(humanError(e)),
  })
  const decisions = list.data?.data ?? []
  const byId = new Map(decisions.map((d) => [d.id, d]))
  const writer = ctx.canWrite
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {writer && (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <Button
            variant="secondary"
            size="small"
            onClick={() => setEditing({ values: blank(ctx.head) })}
          >
            Record a decision
          </Button>
          {ctx.aiAvailable && ctx.versions.length > 0 && (
            <DropdownMenu>
              <DropdownMenu.Trigger asChild>
                <Button variant="invisible" size="small" disabled={suggest.isPending}>
                  <SparklesIcon aria-hidden size={14} />
                  {suggest.isPending ? `Reading v${suggestFrom}…` : 'Suggest from comments'}
                  <ChevronDownIcon aria-hidden size={14} />
                </Button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Content align="start">
                {ctx.versions.map((n) => (
                  <DropdownMenu.Item
                    key={n}
                    onSelect={() => {
                      setSuggestFrom(String(n))
                      suggest.mutate(n)
                    }}
                  >
                    {`v${n}${n === ctx.head ? ' (current)' : ''}`}
                  </DropdownMenu.Item>
                ))}
              </DropdownMenu.Content>
            </DropdownMenu>
          )}
          {!ctx.aiAvailable && ctx.versions.length > 0 && <AiOff label="Suggest from comments" />}
        </div>
      )}
      {drafts && (
        <SidePanelSection
          title="Suggested decisions"
          description="Nothing is saved until you record one."
        >
          {drafts.drafts.length === 0 ? (
            <StateView
              state="empty"
              message={`The model found no decision to propose for v${drafts.version}.`}
            />
          ) : (
            drafts.drafts.map((d, i) => (
              <ListRow
                key={`${d.title}-${i}`}
                interactive={false}
                title={d.title}
                sub={d.statement}
                note={
                  d.source_thread_ids.length
                    ? `Based on ${pluralize(d.source_thread_ids.length, 'comment')}`
                    : undefined
                }
                mark={<OutcomeMark d={d} />}
                action={
                  <span className="tw:flex tw:gap-1">
                    <Button
                      variant="secondary"
                      size="small"
                      onClick={() =>
                        setEditing({
                          values: {
                            ...blank(drafts.version),
                            title: d.title,
                            outcome: d.outcome,
                            statement: d.statement,
                            rationale: d.rationale,
                            source_thread_ids: d.source_thread_ids,
                          },
                        })
                      }
                    >
                      Review and accept
                    </Button>
                    <Button
                      variant="invisible"
                      size="small"
                      onClick={() =>
                        setDrafts((cur) =>
                          cur ? { ...cur, drafts: cur.drafts.filter((_, j) => j !== i) } : cur,
                        )
                      }
                    >
                      Discard
                    </Button>
                  </span>
                }
              />
            ))
          )}
        </SidePanelSection>
      )}
      {list.isPending ? (
        <StateView state="loading" message="Loading decisions…" />
      ) : list.isError ? (
        <StateView
          state="failed"
          message="Decisions couldn’t be loaded."
          action={
            <Button variant="secondary" size="small" onClick={() => void list.refetch()}>
              Try again
            </Button>
          }
        />
      ) : decisions.length === 0 ? (
        <StateView
          state="empty"
          message={
            writer
              ? 'Nothing decided yet. Record what was decided and why; it never changes the document.'
              : 'Nothing decided yet.'
          }
        />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-1">
          {decisions.map((d) => {
            const expanded = open === d.id
            const menu: OverflowMenuItem[] = writer
              ? [
                  {
                    label: 'Edit',
                    onSelect: () => setEditing({ id: d.id, values: fromDecision(d) }),
                  },
                  {
                    label: 'Delete',
                    danger: true,
                    separator: true,
                    onSelect: () => setDeleting(d),
                  },
                ]
              : []
            const replaces = d.supersedes_id ? byId.get(d.supersedes_id) : undefined
            const replacedBy = d.superseded_by_id ? byId.get(d.superseded_by_id) : undefined
            return (
              <div key={d.id} id={`decision-${d.id}`} className="tw:flex tw:flex-col">
                <ListRow
                  title={d.title}
                  sub={[
                    OUTCOMES.find((o) => o.value === d.outcome)?.label,
                    d.superseded ? 'superseded' : null,
                    d.page_id === 'home' && pageChoicesShown(ctx)
                      ? 'on the home page'
                      : d.page_id && ctx.pages?.[d.page_id]
                        ? `on ${ctx.pages[d.page_id]}`
                        : null,
                    d.version_number ? `v${d.version_number}` : null,
                    d.decided_by_name,
                    d.decided_at ? relativeAgo(String(d.decided_at)) : null,
                    originallyLabel(d),
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                  mark={<OutcomeMark d={d} />}
                  muted={d.superseded}
                  expanded={expanded}
                  onClick={() => setOpen(expanded ? null : d.id)}
                  action={
                    menu.length ? (
                      <OverflowMenu
                        label={`Actions for ${d.title}`}
                        items={menu}
                        variant="invisible"
                      />
                    ) : undefined
                  }
                />
                {expanded && (
                  <div
                    className="tw:flex tw:flex-col tw:gap-3"
                    style={{ paddingBottom: 'var(--space-3)' }}
                  >
                    {d.statement && <ProseInline source={d.statement} />}
                    <FactList
                      layout="properties"
                      wrapLabels
                      facts={[
                        ...(d.rationale
                          ? [{ label: 'Why', value: <ProseInline source={d.rationale} /> }]
                          : []),
                        ...(d.superseded_by_id
                          ? [
                              {
                                label: 'Replaced by',
                                value: (
                                  <Button
                                    variant="inline"
                                    onClick={() => setOpen(d.superseded_by_id!)}
                                  >
                                    {replacedBy?.title ?? 'A newer decision'}
                                  </Button>
                                ),
                              },
                            ]
                          : []),
                        ...(d.supersedes_id
                          ? [
                              {
                                label: 'Replaces',
                                value: (
                                  <Button
                                    variant="inline"
                                    onClick={() => setOpen(d.supersedes_id!)}
                                  >
                                    {replaces?.title ?? 'An earlier decision'}
                                  </Button>
                                ),
                              },
                            ]
                          : []),
                        ...(d.source_threads.length > 0
                          ? [
                              {
                                label: 'From comments',
                                value: (
                                  <span className="tw:flex tw:flex-col tw:gap-1">
                                    {d.source_threads.map((src, i) =>
                                      src.available && src.url ? (
                                        <AppLink key={src.id ?? i} href={src.url}>
                                          {`${src.label ?? 'Comment'}${src.version_number ? ` on v${src.version_number}` : ''}`}
                                        </AppLink>
                                      ) : (
                                        <span key={src.id ?? i}>No longer available</span>
                                      ),
                                    )}
                                  </span>
                                ),
                              },
                            ]
                          : []),
                        ...(d.recorded_by_name
                          ? [{ label: 'Recorded by', value: d.recorded_by_name }]
                          : []),
                      ]}
                    />
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
      {editing && (
        <DecisionForm
          ctx={ctx}
          decisions={decisions}
          editing={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            setDrafts(null)
            void refresh()
          }}
        />
      )}
      {deleting && (
        <ConfirmAction
          open
          title="Delete this decision?"
          body="The record of it is lost."
          confirmLabel="Delete"
          busy={remove.isPending}
          tone="danger"
          error={remove.error instanceof Error ? humanError(remove.error) : undefined}
          onCancel={() => {
            remove.reset()
            setDeleting(null)
          }}
          onConfirm={() => remove.mutate(deleting)}
        />
      )}
    </div>
  )
}

function DecisionForm({
  ctx,
  decisions,
  editing,
  onClose,
  onSaved,
}: {
  ctx: DecisionsContext
  decisions: Decision[]
  editing: { id?: string; values: FormValues }
  onClose: () => void
  onSaved: () => void
}) {
  const client = decisionsApi(ctx.api, ctx.id)
  const ids = {
    title: useId(),
    outcome: useId(),
    by: useId(),
    on: useId(),
    version: useId(),
    statement: useId(),
    rationale: useId(),
    replaces: useId(),
    page: useId(),
  }
  const pageChoices = Object.entries(ctx.pages ?? {})
  const [v, setV] = useState<FormValues>(editing.values)
  const [problem, setProblem] = useState<string | undefined>()
  const set = (patch: Partial<FormValues>) => setV((cur) => ({ ...cur, ...patch }))
  const threads = useQuery({ queryKey: keys(ctx.id).threads, queryFn: client.threads })
  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = {
        title: v.title.trim(),
        outcome: v.outcome,
        statement: v.statement,
        rationale: v.rationale,
        decided_by_name: v.decided_by_name.trim() || null,
        ...(v.decided_at !== editing.values.decided_at
          ? {
              decided_at: v.decided_at ? new Date(`${v.decided_at}T12:00:00Z`).toISOString() : null,
            }
          : {}),
        version_number: v.version_number ? Number(v.version_number) : null,
        supersedes_id: v.supersedes_id || null,
        source_thread_ids: v.source_thread_ids,
        ...(pageChoices.length > 0
          ? {
              page_id:
                v.page_id === WHOLE && !v.version_number
                  ? null
                  : v.page_id && v.page_id !== WHOLE
                    ? v.page_id
                    : 'home',
            }
          : {}),
      }
      return client.save(body, editing.id)
    },
    meta: { errorShownInline: true },
    onSuccess: () => {
      toast.success('Decision saved')
      onSaved()
    },
  })
  const server = placeErrors(save.error, {
    title: [],
    decided_by_name: [],
    decided_at: [],
    statement: [],
    rationale: [],
  })
  const replaceable = decisions.filter(
    (d) =>
      d.id !== editing.id &&
      ((d.outcome === 'accepted' && !d.superseded) || d.id === v.supersedes_id),
  )
  const options = threads.data ?? []
  const shown = [
    ...options.slice(0, 50),
    ...options.slice(50).filter((t) => v.source_thread_ids.includes(t.id)),
  ]
  return (
    <DialogShell
      open
      size="large"
      title={editing.id ? 'Edit decision' : 'Record a decision'}
      initialFocusId={ids.title}
      error={problem ?? server.rest}
      onDismiss={save.isPending ? () => undefined : onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={save.isPending}>
            Cancel
          </Button>
          <Button
            disabled={save.isPending}
            onClick={() => {
              if (!v.title.trim()) {
                setProblem('Give the decision a title.')
                return
              }
              setProblem(undefined)
              save.mutate()
            }}
          >
            {save.isPending ? 'Saving…' : 'Save decision'}
          </Button>
        </>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-3">
        <FormGroup state={server.at('title') ? 'error' : 'default'}>
          <Label htmlFor={ids.title}>Decision</Label>
          <TextInput
            id={ids.title}
            maxLength={200}
            placeholder="One line: what was decided"
            value={v.title}
            onValueChange={(title) => set({ title })}
          />
          {server.at('title') && (
            <FormGroup.Error role="alert">{server.at('title')}</FormGroup.Error>
          )}
        </FormGroup>
        <div className="tw:flex tw:flex-wrap tw:gap-3">
          <FormGroup>
            <Label htmlFor={ids.outcome}>Outcome</Label>
            <Select
              id={ids.outcome}
              items={OUTCOMES}
              value={v.outcome}
              onValueChange={(outcome) => set({ outcome: outcome as Outcome })}
            />
          </FormGroup>
          <FormGroup state={server.at('decided_by_name') ? 'error' : 'default'}>
            <Label htmlFor={ids.by}>Decided by</Label>
            <TextInput
              id={ids.by}
              maxLength={200}
              placeholder="e.g. CEO, product review"
              value={v.decided_by_name}
              onValueChange={(decided_by_name) => set({ decided_by_name })}
            />
            {server.at('decided_by_name') && (
              <FormGroup.Error role="alert">{server.at('decided_by_name')}</FormGroup.Error>
            )}
          </FormGroup>
          <FormGroup state={server.at('decided_at') ? 'error' : 'default'}>
            <Label htmlFor={ids.on}>Decided on</Label>
            <TextInput
              id={ids.on}
              type="date"
              value={v.decided_at}
              onValueChange={(decided_at) => set({ decided_at })}
            />
            {server.at('decided_at') && (
              <FormGroup.Error role="alert">{server.at('decided_at')}</FormGroup.Error>
            )}
          </FormGroup>
          <FormGroup>
            <Label htmlFor={ids.version}>Version</Label>
            <Select
              id={ids.version}
              items={[
                { value: NONE, label: 'None' },
                ...ctx.versions.map((n) => ({ value: String(n), label: `v${n}` })),
              ]}
              value={v.version_number || NONE}
              onValueChange={(version_number) =>
                set({ version_number: version_number === NONE ? '' : version_number })
              }
            />
          </FormGroup>
        </div>
        {pageChoices.length > 0 && (
          <FormGroup>
            <Label htmlFor={ids.page}>About</Label>
            <Select
              id={ids.page}
              items={[
                { value: NONE, label: 'The home page' },
                ...pageChoices.map(([pid, title]) => ({ value: pid, label: title })),
                ...(v.version_number ? [] : [{ value: WHOLE, label: 'The whole artifact' }]),
              ]}
              value={v.page_id === WHOLE && v.version_number ? NONE : v.page_id || NONE}
              onValueChange={(page_id) => set({ page_id: page_id === NONE ? '' : page_id })}
            />
          </FormGroup>
        )}
        <FormGroup state={server.at('statement') ? 'error' : 'default'}>
          <Label htmlFor={ids.statement}>Statement</Label>
          <Textarea
            id={ids.statement}
            minRows={3}
            maxLength={20000}
            placeholder="The decision itself (Markdown)."
            value={v.statement}
            onValueChange={(statement) => set({ statement })}
          />
          {server.at('statement') && (
            <FormGroup.Error role="alert">{server.at('statement')}</FormGroup.Error>
          )}
        </FormGroup>
        <FormGroup state={server.at('rationale') ? 'error' : 'default'}>
          <Label htmlFor={ids.rationale}>Rationale</Label>
          <Textarea
            id={ids.rationale}
            minRows={3}
            maxLength={20000}
            placeholder="Why (Markdown)."
            value={v.rationale}
            onValueChange={(rationale) => set({ rationale })}
          />
          {server.at('rationale') && (
            <FormGroup.Error role="alert">{server.at('rationale')}</FormGroup.Error>
          )}
        </FormGroup>
        <FormGroup>
          <Label htmlFor={ids.replaces}>Replaces</Label>
          <Select
            id={ids.replaces}
            items={[
              { value: NONE, label: 'Nothing' },
              ...replaceable.map((d) => ({ value: d.id, label: d.title })),
            ]}
            value={v.supersedes_id || NONE}
            onValueChange={(supersedes_id) =>
              set({ supersedes_id: supersedes_id === NONE ? '' : supersedes_id })
            }
          />
        </FormGroup>
        <SettingGroup title="Comments it came from">
          {threads.isPending ? (
            <StateView state="loading" message="Loading comments…" />
          ) : threads.isError ? (
            <StateView
              state="failed"
              action={
                <Button variant="secondary" size="small" onClick={() => void threads.refetch()}>
                  Try again
                </Button>
              }
              message="Comments couldn’t be loaded, so none can be picked."
            />
          ) : shown.length === 0 ? (
            <StateView state="empty" message="No comments yet." />
          ) : (
            <div className="tw:flex tw:flex-col tw:gap-2">
              {shown.map((t) => (
                <Checkbox
                  key={t.id}
                  checked={v.source_thread_ids.includes(t.id)}
                  onCheckedChange={(on) =>
                    set({
                      source_thread_ids:
                        on === true
                          ? [...v.source_thread_ids, t.id]
                          : v.source_thread_ids.filter((x) => x !== t.id),
                    })
                  }
                >
                  {t.label}
                </Checkbox>
              ))}
            </div>
          )}
        </SettingGroup>
      </div>
    </DialogShell>
  )
}

function pageChoicesShown(ctx: DecisionsContext): boolean {
  return Object.keys(ctx.pages ?? {}).length > 0
}
