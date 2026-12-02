import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import {
  ConfirmAction,
  FactList,
  LongList,
  matchesAllTerms,
  QUICK_FILTER_THRESHOLD,
  RowActions,
  StateView,
  type Fact,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { placeErrors } from '../../api/errorMessages'
import {
  INSTRUCTION_TEXT_FIELD,
  instructionTextError,
  standingFailure,
  standingFailureCode,
  standingKeys,
  type StandingApi,
  type StandingInstruction,
} from './standing'
import { formatNumber } from '../../patterns/numberFormat'

interface EditFailure {
  message: string
  superseded: boolean
}

function EditInstructionDialog({
  initial,
  busy,
  reloading,
  failure,
  fieldError,
  unsaved,
  onCancel,
  onSave,
  onReload,
}: {
  initial: string
  busy: boolean
  reloading: boolean
  failure: EditFailure | null
  fieldError: string | undefined
  unsaved: string | null
  onCancel: () => void
  onSave: (text: string) => void
  onReload: (draft: string) => void
}) {
  const [draft, setDraft] = useState(initial)
  const text = draft.trim()
  return (
    <ConfirmAction
      open
      title="Edit instruction"
      tone="primary"
      confirmLabel="Save changes"
      busyLabel="Saving…"
      busy={busy}
      confirmDisabled={reloading || text === '' || text === initial.trim()}
      onCancel={onCancel}
      onConfirm={() => onSave(text)}
    >
      <FormGroup state={fieldError ? 'error' : 'default'}>
        <Textarea
          aria-label="Instruction text"
          value={draft}
          onValueChange={setDraft}
          minRows={3}
          maxRows={10}
          disabled={reloading}
        />
        {fieldError && <FormGroup.Error role="alert">{fieldError}</FormGroup.Error>}
      </FormGroup>
      {unsaved !== null && <p>Your unsaved text: {unsaved}</p>}
      {failure && (
        <p role="alert">
          {failure.message}{' '}
          {failure.superseded && (
            <Button
              variant="secondary"
              size="small"
              disabled={reloading}
              onClick={() => onReload(draft)}
            >
              {reloading ? 'Reloading…' : 'Reload'}
            </Button>
          )}
        </p>
      )}
    </ConfirmAction>
  )
}

function AddInstruction({
  adding,
  error,
  onAdd,
}: {
  adding: boolean
  error: string | undefined
  onAdd: (text: string) => Promise<unknown>
}) {
  const fieldId = useId()
  const [draft, setDraft] = useState('')
  const text = draft.trim()
  const submit = () => {
    if (text === '' || adding) return
    const submitted = text
    onAdd(submitted).then(
      () => setDraft((current) => (current.trim() === submitted ? '' : current)),
      () => undefined,
    )
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-2 tw:mb-4">
      <FormGroup state={error ? 'error' : 'default'} className="tw:gap-2">
        <Label htmlFor={fieldId}>Add an instruction</Label>
        <Textarea
          id={fieldId}
          value={draft}
          onValueChange={setDraft}
          minRows={2}
          maxRows={6}
          placeholder="Something your agent should always do for you, for example: answer in Czech."
        />
        {error && <FormGroup.Error role="alert">{error}</FormGroup.Error>}
      </FormGroup>
      <div>
        <Button
          type="button"
          variant="primary"
          size="small"
          disabled={adding}
          disabledReason={text === '' ? 'Write the instruction first.' : undefined}
          onClick={submit}
        >
          Add
        </Button>
      </div>
    </div>
  )
}

function sharingNote(item: StandingInstruction): string | null {
  if (!item.shared) return null
  return item.shared_outdated
    ? 'Shared in its earlier wording. Share again to update it.'
    : 'Shared with everyone who uses this agent.'
}

export function StandingInstructions({
  api,
  agentId,
  inPanel = false,
  canShare = false,
  active = true,
  intro,
  onEditing,
}: {
  api: StandingApi
  agentId: string | null
  inPanel?: boolean
  canShare?: boolean
  active?: boolean
  intro?: ReactNode
  onEditing?: (editing: boolean) => void
}) {
  const queryClient = useQueryClient()
  const key = standingKeys(agentId ?? '')
  const [editing, setEditing] = useState<StandingInstruction | null>(null)
  const [editFailure, setEditFailure] = useState<EditFailure | null>(null)
  const [unsaved, setUnsaved] = useState<string | null>(null)
  const [reloading, setReloading] = useState(false)
  const editGeneration = useRef(0)
  const openEdit = (item: StandingInstruction | null) => {
    editGeneration.current += 1
    edit.reset()
    setReloading(false)
    setEditFailure(null)
    setUnsaved(null)
    setEditing(item)
  }
  const isEditing = editing !== null
  useEffect(() => {
    onEditing?.(isEditing)
    return () => onEditing?.(false)
  }, [isEditing, onEditing])
  const list = useQuery({
    queryKey: key,
    queryFn: () => api.list(agentId ?? ''),
    enabled: agentId !== null,
  })
  const refetchList = list.refetch
  const wasActive = useRef(active)
  useEffect(() => {
    if (active && !wasActive.current && agentId !== null) void refetchList()
    wasActive.current = active
  }, [active, agentId, refetchList])
  const refresh = () => queryClient.invalidateQueries({ queryKey: key })
  const fail = (e: Error) => toast.error(standingFailure(e))

  const undo = useMutation({
    mutationFn: (revisionId: string) => api.undo(agentId ?? '', revisionId),
    onSuccess: () => {
      toast.success('Change undone.')
      return refresh()
    },
    onError: (e) => {
      fail(e)
      return refresh()
    },
  })
  const add = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (text: string) => api.add(agentId ?? '', text),
    onSuccess: refresh,
    onError: (e) => {
      if (placeErrors(e, INSTRUCTION_TEXT_FIELD).rest) fail(e)
    },
  })
  const edit = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: ({ id, text, revision }: { id: string; text: string; revision: string }) =>
      api.edit(agentId ?? '', id, text, revision),
    onSuccess: () => {
      openEdit(null)
      return refresh()
    },
    onError: (e) => {
      const code = standingFailureCode(e)
      if (code === 'instruction_not_found') {
        fail(e)
        openEdit(null)
        return refresh()
      }
      if (!placeErrors(e, INSTRUCTION_TEXT_FIELD).rest) return
      setEditFailure({ message: standingFailure(e), superseded: code === 'revision_superseded' })
    },
  })
  const share = useMutation({
    mutationFn: ({ id, on }: { id: string; on: boolean }) =>
      on ? api.share(agentId ?? '', id) : api.unshare(agentId ?? '', id),
    onSuccess: (_r, { on }) => {
      toast.success(on ? 'Instruction shared.' : 'Instruction no longer shared.')
      return refresh()
    },
    onError: (e) => {
      fail(e)
      return refresh()
    },
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.remove(agentId ?? '', id),
    onSuccess: (removed) => {
      toast.success('Instruction removed.', {
        action: { label: 'Undo', onClick: () => undo.mutate(removed.revision_id) },
      })
      return refresh()
    },
    onError: fail,
  })

  if (agentId === null)
    return (
      <p>
        Your agent starts once you follow an artifact. After that you can tell it how to work for
        you, here or in a chat.
      </p>
    )
  if (list.isError)
    return (
      <StateView
        state="failed"
        message={standingFailure(list.error)}
        action={
          <Button variant="secondary" onClick={() => void list.refetch()}>
            Try again
          </Button>
        }
      />
    )
  if (list.isPending) return <StateView state="loading" message="Loading your instructions…" />

  const { data: items, limits } = list.data
  const busy = edit.isPending || remove.isPending || undo.isPending || share.isPending
  const mayShare = inPanel && canShare && list.data.is_agent_owner
  const shareActions = (item: StandingInstruction) => {
    if (!mayShare) return []
    const current = item.shared && !item.shared_outdated
    return [
      {
        label: current ? 'Stop sharing' : item.shared ? 'Share again' : 'Share',
        disabled: busy,
        onClick: () => share.mutate({ id: item.id, on: !current }),
      },
      ...(item.shared && item.shared_outdated
        ? [
            {
              label: 'Stop sharing',
              disabled: busy,
              onClick: () => share.mutate({ id: item.id, on: false }),
            },
          ]
        : []),
    ]
  }
  const facts: Fact[] = items.map((item, index) => ({
    label: `Instruction ${index + 1}`,
    key: item.id,
    value: (
      <>
        <span>{item.text}</span>
        {inPanel && sharingNote(item) ? (
          <span className="tw:block tw:text-sm tw:text-muted-foreground">{sharingNote(item)}</span>
        ) : null}{' '}
        <RowActions
          actions={[
            { label: 'Edit', disabled: busy, onClick: () => openEdit(item) },
            ...shareActions(item),
            { label: 'Remove', disabled: busy, onClick: () => remove.mutate(item.id) },
          ]}
        />
      </>
    ),
  }))
  const texts = new Map(items.map((item) => [item.id, item.text]))

  return (
    <>
      {intro !== undefined ? (
        intro
      ) : inPanel ? (
        <p>
          What this agent does for you every time. Say it in a chat, for example “from now on answer
          in Czech”, or add it here. These instructions are not used in team channels.
        </p>
      ) : (
        <p>
          What your agent does for you every time. Say it in a chat, for example “from now on answer
          in Czech”, or add it here. Only you can see them.
        </p>
      )}
      {inPanel && list.data.shared_with_you.length > 0 ? (
        <>
          <h4 className="tw:m-0">Shared by the owner</h4>
          <p>
            The owner shared these with everyone who uses this agent. Yours win when they disagree.
          </p>
          <LongList
            rows={list.data.shared_with_you.map((shared, index) => ({
              label: `Shared with you ${index + 1}`,
              key: shared.id,
              value: shared.text,
            }))}
            noun={{ one: 'shared instruction', other: 'shared instructions' }}
            searchFrom={QUICK_FILTER_THRESHOLD}
            matches={(fact, term) => matchesAllTerms([fact.label, String(fact.value)], term)}
          >
            {(visible, state) =>
              state === 'nothing_found' ? (
                <StateView state="nothing_found" message="Nothing matches your search." />
              ) : (
                <FactList facts={visible} />
              )
            }
          </LongList>
        </>
      ) : null}
      <AddInstruction
        adding={add.isPending}
        error={instructionTextError(add.error, placeErrors(add.error, INSTRUCTION_TEXT_FIELD))}
        onAdd={(text) => add.mutateAsync(text)}
      />
      {facts.length === 0 ? (
        <StateView state="empty" message="No standing instructions yet." />
      ) : (
        <LongList
          rows={facts}
          noun={{ one: 'instruction', other: 'instructions' }}
          searchFrom={QUICK_FILTER_THRESHOLD}
          matches={(fact, term) =>
            matchesAllTerms([fact.label, texts.get(String(fact.key ?? '')) ?? ''], term)
          }
        >
          {(visible, state) =>
            state === 'nothing_found' ? (
              <StateView state="nothing_found" message="Nothing matches your search." />
            ) : (
              <FactList facts={visible} />
            )
          }
        </LongList>
      )}
      <p>
        {limits.count} of {limits.max_count} instructions · {formatNumber(limits.chars)} of{' '}
        {formatNumber(limits.max_chars)} characters used.
      </p>
      {editing && (
        <EditInstructionDialog
          key={`${editing.id}:${editing.revision_id}`}
          initial={editing.text}
          busy={edit.isPending}
          reloading={reloading}
          failure={editFailure}
          fieldError={instructionTextError(
            edit.error,
            placeErrors(edit.error, INSTRUCTION_TEXT_FIELD),
          )}
          unsaved={unsaved}
          onCancel={() => openEdit(null)}
          onSave={(text) => edit.mutate({ id: editing.id, text, revision: editing.revision_id })}
          onReload={(draft) => {
            const id = editing.id
            const generation = editGeneration.current
            if (reloading) return
            setReloading(true)
            void api.list(agentId ?? '').then(
              (fresh) => {
                if (generation !== editGeneration.current) return
                queryClient.setQueryData(key, fresh)
                const latest = fresh.data.find((item) => item.id === id)
                setReloading(false)
                if (!latest) {
                  openEdit(null)
                  return
                }
                setEditFailure(null)
                setUnsaved(draft)
                setEditing(latest)
              },
              (e: Error) => {
                if (generation !== editGeneration.current) return
                setReloading(false)
                fail(e)
              },
            )
          }}
        />
      )}
    </>
  )
}
