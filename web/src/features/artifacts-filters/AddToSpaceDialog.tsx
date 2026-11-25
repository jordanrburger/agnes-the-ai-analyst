import { Button, Checkbox, TextInput } from '@keboola/design'
import { FolderIcon, Plus, X } from '@keboola/design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { DialogShell, KindTile, ListSearch, StateView } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { toast } from '../../patterns/toast'
import { artifactDetailApi } from '../artifact-detail/api'
import { artifactCount } from '../artifact-detail/InSpaces'
import { KEYS } from './api'
import { createSpaceArtifact, setUpSpace } from './NewSpaceDialog'
import type { ArtifactRowData } from './types'

export interface SpaceRow {
  id: string
  title?: string | null
  space_member_count?: number | null
  space_locked_count?: number | null
  spaces?: readonly { id: string }[] | null
  capabilities?: { edit?: boolean } | null
}

export type SpaceState = 'on' | 'off' | 'some'

export interface SpaceOption {
  space: SpaceRow
  name: string
  initial: SpaceState
  editable: boolean
  pending?: boolean
  inside?: readonly string[]
}

export interface MembershipOp {
  space: string
  member: string
  op: 'add' | 'remove'
  position?: number | null
  group_label?: string | null
}

const SPACES_KEY = ['artifact-spaces'] as const
const SEARCH_ID = 'add-to-space-search'
const BODY_ID = 'add-to-space-body'
const NEW_PREFIX = 'new-space:'

export function loadSpaces(api: ApiClient): Promise<SpaceRow[]> {
  return artifactDetailApi(api).allSpaces()
}

export function useSpaces(api: ApiClient, enabled: boolean) {
  return useAllSpaces(() => loadSpaces(api), enabled)
}

export function useAllSpaces(load: () => Promise<SpaceRow[]>, enabled: boolean) {
  return useQuery({
    queryKey: SPACES_KEY,
    queryFn: load,
    enabled,
    staleTime: 60_000,
  })
}

export function parentMap(spaces: readonly SpaceRow[]) {
  return new Map(spaces.map((space) => [space.id, space.spaces ?? []]))
}

export function ancestorsOf(
  spaceId: string,
  spaces: readonly SpaceRow[],
  parents = parentMap(spaces),
): Set<string> {
  const seen = new Set<string>()
  const queue = [spaceId]
  while (queue.length) {
    for (const parent of parents.get(queue.pop() ?? '') ?? []) {
      if (seen.has(parent.id)) continue
      seen.add(parent.id)
      queue.push(parent.id)
    }
  }
  return seen
}

export function canEditSomeSpace(spaces: SpaceRow[] | undefined): boolean {
  return (spaces ?? []).some((space) => space.capabilities?.edit === true)
}

export function withApplied(
  artifacts: ArtifactRowData[],
  applied: MembershipOp[],
): ArtifactRowData[] {
  if (applied.length === 0) return artifacts
  return artifacts.map((row) => {
    let spaces = [...(row.spaces ?? [])]
    for (const each of applied) {
      if (each.member !== row.id) continue
      spaces = spaces.filter((parent) => parent.id !== each.space)
      if (each.op === 'add') spaces.push({ id: each.space, title: '' })
    }
    return { ...row, spaces }
  })
}

function inSpace(row: ArtifactRowData, spaceId: string) {
  return (row.spaces ?? []).some((parent) => parent.id === spaceId)
}

function eligible(option: SpaceOption, artifacts: ArtifactRowData[]) {
  return artifacts.filter(
    (row) => row.id !== option.space.id && !(option.inside ?? []).includes(row.id),
  )
}

export function spaceOptions(spaces: SpaceRow[], artifacts: ArtifactRowData[]): SpaceOption[] {
  const parents = parentMap(spaces)
  const options = spaces.flatMap((space): SpaceOption[] => {
    const candidates = artifacts.filter((row) => row.id !== space.id)
    if (candidates.length === 0) return []
    const above = ancestorsOf(space.id, spaces, parents)
    const inside = candidates
      .filter((row) => above.has(row.id) && !inSpace(row, space.id))
      .map((row) => row.id)
    const members = candidates.filter((row) => !inside.includes(row.id))
    const held = members.filter((row) => inSpace(row, space.id)).length
    const editable = space.capabilities?.edit === true
    if (!editable && held === 0) return []
    return [
      {
        space,
        name: space.title || 'Untitled space',
        initial:
          members.length === 0 || held === 0 ? 'off' : held === members.length ? 'on' : 'some',
        editable: editable && members.length > 0,
        ...(inside.length ? { inside } : {}),
      },
    ]
  })
  const rank = (option: SpaceOption) => (option.initial === 'off' ? 1 : 0)
  return options.sort((a, b) => rank(a) - rank(b))
}

export function nextState(current: SpaceState, initial: SpaceState): SpaceState {
  if (current === 'some') return 'on'
  if (current === 'on') return 'off'
  return initial === 'some' ? 'some' : 'on'
}

export function membershipOps(
  options: SpaceOption[],
  desired: Record<string, SpaceState>,
  artifacts: ArtifactRowData[],
): MembershipOp[] {
  return options.flatMap((option) => {
    const want = desired[option.space.id] ?? option.initial
    if (want === option.initial || want === 'some') return []
    return eligible(option, artifacts)
      .filter((row) =>
        want === 'on' ? !inSpace(row, option.space.id) : inSpace(row, option.space.id),
      )
      .map((row) => ({
        space: option.space.id,
        member: row.id,
        op: want === 'on' ? ('add' as const) : ('remove' as const),
      }))
  })
}

export function rowChange(
  option: SpaceOption,
  state: SpaceState,
  artifacts: ArtifactRowData[],
): { text: string; removing: boolean } | null {
  const members = eligible(option, artifacts)
  const total = members.length
  const held = members.filter((row) => inSpace(row, option.space.id)).length
  if (option.pending) return { text: 'New · will be made when you save', removing: false }
  if (total === 0) return { text: 'Already inside this one', removing: false }
  if (state === option.initial) {
    return option.initial === 'some' ? { text: `In ${held} of ${total}`, removing: false } : null
  }
  if (state === 'on') {
    const adding = total - held
    return {
      text: total === 1 ? 'Will be added' : `${pluralize(adding, 'artifact')} will be added`,
      removing: false,
    }
  }
  if (state === 'off')
    return {
      text: total === 1 ? 'Will be removed' : `${pluralize(held, 'artifact')} will be removed`,
      removing: true,
    }
  return null
}

function changedSpaces(ops: MembershipOp[], op: MembershipOp['op']) {
  return [...new Set(ops.filter((each) => each.op === op).map((each) => each.space))]
}

export function changeLabel(ops: MembershipOp[], nameOf: (id: string) => string): string {
  const added = changedSpaces(ops, 'add')
  const removed = changedSpaces(ops, 'remove')
  const target = (ids: string[]) =>
    ids.length === 1 ? nameOf(ids[0] ?? '') : pluralize(ids.length, 'space')
  if (added.length && removed.length)
    return `Add to ${pluralize(added.length, 'space')} · remove from ${pluralize(removed.length, 'space')}`
  if (added.length) return `Add to ${target(added)}`
  if (removed.length) return `Remove from ${target(removed)}`
  return 'Add to space'
}

export function doneMessage(
  ops: MembershipOp[],
  nameOf: (id: string) => string,
  selected = 1,
): string {
  const added = changedSpaces(ops, 'add')
  const removed = changedSpaces(ops, 'remove')
  const what = selected > 1 ? `${pluralize(selected, 'artifact')} ` : ''
  if (added.length === 1 && removed.length === 0) return `Added ${what}to ${nameOf(added[0] ?? '')}`
  if (removed.length === 1 && added.length === 0)
    return `Removed ${what}from ${nameOf(removed[0] ?? '')}`
  if (removed.length === 0) return `Added to ${pluralize(added.length, 'space')}`
  if (added.length === 0) return `Removed from ${pluralize(removed.length, 'space')}`
  return `Updated ${pluralize(added.length + removed.length, 'space')}`
}

async function withPlaces(api: ApiClient, ops: MembershipOp[]): Promise<MembershipOp[]> {
  const details = artifactDetailApi(api)
  const spaces = [...new Set(ops.filter((each) => each.op === 'remove').map((each) => each.space))]
  const places = new Map<string, { position?: number | null; group_label?: string | null }>()
  await Promise.all(
    spaces.map(async (space) => {
      for (const row of (await details.spaceMembers(space)).data)
        places.set(`${space}/${row.id}`, { position: row.position, group_label: row.group_label })
    }),
  )
  return ops.map((each) =>
    each.op === 'remove' ? { ...each, ...places.get(`${each.space}/${each.member}`) } : each,
  )
}

async function applyOps(api: ApiClient, ops: MembershipOp[]) {
  const details = artifactDetailApi(api)
  const done: MembershipOp[] = []
  for (const each of ops) {
    try {
      if (each.op === 'add')
        await details.addSpaceMember(each.space, each.member, {
          position: each.position ?? null,
          group_label: each.group_label ?? null,
        })
      else await details.removeSpaceMember(each.space, each.member)
      done.push(each)
    } catch (failure) {
      return { done, failed: each, failure }
    }
  }
  return { done, failed: null, failure: null }
}

function reverse(ops: MembershipOp[]): MembershipOp[] {
  return [...ops].reverse().map((each) => ({ ...each, op: each.op === 'add' ? 'remove' : 'add' }))
}

function failureReason(failure: unknown) {
  const text = failure instanceof Error ? failure.message : ''
  return text && !/^\d{3}\b/.test(text) ? text : 'The server refused the change.'
}

export function AddToSpaceDialog({
  api,
  artifacts: selected,
  onDone,
}: {
  api: ApiClient
  artifacts: ArtifactRowData[]
  onDone: () => void
}) {
  const cache = useQueryClient()
  const spaces = useSpaces(api, true)
  const [desired, setDesired] = useState<Record<string, SpaceState>>({})
  const [term, setTerm] = useState('')
  const [naming, setNaming] = useState<string | null>(null)
  const [pending, setPending] = useState<{ key: string; name: string }[]>([])
  const counter = useRef(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()
  const nameId = useId()
  const [applied, setApplied] = useState<MembershipOp[]>([])
  const created = useRef(new Map<string, string>())
  const ready = useRef(new Set<string>())
  const artifacts = withApplied(selected, applied)

  const made: SpaceOption[] = pending.map(({ key, name }) => ({
    space: { id: key, title: name, capabilities: { edit: true } },
    name,
    initial: 'off',
    editable: true,
    pending: true,
  }))
  const options = [...spaceOptions(spaces.data ?? [], artifacts), ...made]
  const names = new Map(options.map((option) => [option.space.id, option.name]))
  const nameOf = (id: string) => names.get(id) ?? 'the space'
  const ops = membershipOps(options, desired, artifacts)
  const searchable = options.length > QUICK_FILTER_THRESHOLD
  const shown = term ? options.filter((option) => matchesAllTerms(option.name, term)) : options
  const held = shown.filter((option) => option.initial !== 'off')
  const others = shown.filter((option) => option.initial === 'off')
  const single = artifacts.length === 1
  const title = single
    ? `Spaces for “${artifacts[0]?.title || 'Untitled artifact'}”`
    : `Spaces for ${pluralize(artifacts.length, 'artifact')}`
  const idle = held.length > 0 ? 'No changes' : 'Add to space'

  const refresh = () =>
    Promise.all([
      cache.invalidateQueries({ queryKey: KEYS.all }),
      cache.invalidateQueries({ queryKey: SPACES_KEY }),
    ])

  const submit = async () => {
    setBusy(true)
    setError(undefined)
    const real = new Map<string, string>()
    for (const option of made) {
      if ((desired[option.space.id] ?? 'off') !== 'on') continue
      try {
        let id = created.current.get(option.space.id)
        if (!id) {
          id = (await createSpaceArtifact(api, option.name)).id
          created.current.set(option.space.id, id)
        }
        if (!ready.current.has(id)) {
          await setUpSpace(api, id)
          ready.current.add(id)
        }
        real.set(option.space.id, id)
        names.set(id, option.name)
      } catch {
        setBusy(false)
        setError(
          created.current.has(option.space.id)
            ? `“${option.name}” was made, but its setup didn’t finish. Try again to finish; if you cancel, it stays in Artifacts and you can finish it from its Spaces section.`
            : `Couldn’t make the space “${option.name}”. Try again.`,
        )
        return
      }
    }
    let placed: MembershipOp[]
    try {
      placed = await withPlaces(
        api,
        ops.map((each) => ({ ...each, space: real.get(each.space) ?? each.space })),
      )
    } catch {
      setBusy(false)
      setError(
        'Couldn’t check where the artifacts sit in their spaces, so nothing changed. Try again.',
      )
      return
    }
    const result = await applyOps(api, placed)
    const saved = [...applied, ...result.done]
    if (result.failed) {
      if (real.size > 0) {
        setPending((now) => now.filter((each) => !real.has(each.key)))
        setDesired((now) =>
          Object.fromEntries(
            Object.entries(now).map(([key, value]) => [real.get(key) ?? key, value]),
          ),
        )
      }
      setApplied(saved)
      await refresh()
      setBusy(false)
      const verb = result.failed.op === 'add' ? 'add to' : 'remove from'
      const savedSpaces = new Set(result.done.map((each) => each.space)).size
      const kept = savedSpaces
        ? ` Changes to ${pluralize(savedSpaces, 'other space')} were saved.`
        : ''
      setError(
        `Couldn’t ${verb} ${nameOf(result.failed.space)}. ${failureReason(result.failure)}${kept} Try again to finish.`,
      )
      return
    }
    void refresh()
    toast.success(doneMessage(saved, nameOf, selected.length), {
      action: {
        label: 'Undo',
        onClick: () => {
          void applyOps(api, reverse(saved)).then(async (undo) => {
            await refresh()
            if (undo.failed) toast.error('Couldn’t undo every change. Open the space to check.')
            else toast.success('Undone')
          })
        },
      },
    })
    onDone()
  }

  const create = () => {
    const name = (naming ?? '').trim()
    if (!name) return
    counter.current += 1
    const id = `${NEW_PREFIX}${counter.current}`
    setPending((now) => [...now, { key: id, name }])
    setDesired((now) => ({ ...now, [id]: 'on' }))
    setNaming(null)
    setTerm('')
  }

  const row = (option: SpaceOption) => {
    const state = desired[option.space.id] ?? option.initial
    const count = option.space.space_member_count
    const change = rowChange(option, state, artifacts)
    const looped = change?.text === 'Already inside this one'
    const meta = [
      change && !change.removing ? change.text : null,
      option.pending || count == null || looped
        ? null
        : artifactCount(count, option.space.space_locked_count ?? 0),
      option.editable || looped ? null : 'Only its editors can change this',
    ]
      .filter(Boolean)
      .join(' · ')
    return (
      <li key={option.space.id} className="space-picker__row">
        <Checkbox
          id={`space-${option.space.id}`}
          checked={state === 'some' ? 'indeterminate' : state === 'on'}
          disabled={!option.editable || busy}
          onCheckedChange={() =>
            setDesired((now) => ({
              ...now,
              [option.space.id]: nextState(now[option.space.id] ?? option.initial, option.initial),
            }))
          }
        >
          <span className="space-picker__name">
            <KindTile kind="page" size={24}>
              <FolderIcon aria-hidden size={13} />
            </KindTile>
            <span className="space-picker__text">
              <span className="space-picker__title">{option.name}</span>
              {change?.removing ? (
                <span className="space-picker__meta space-picker__meta--remove">{change.text}</span>
              ) : meta ? (
                <span className="space-picker__meta">{meta}</span>
              ) : null}
            </span>
          </span>
        </Checkbox>
      </li>
    )
  }

  const group = (label: string, list: SpaceOption[]) =>
    list.length === 0 ? null : (
      <div className="space-picker__group" role="group" aria-label={label}>
        {held.length > 0 && others.length > 0 && <p className="space-picker__label">{label}</p>}
        <ul className="space-picker__list">{list.map(row)}</ul>
      </div>
    )

  return (
    <DialogShell
      open
      title={title}
      error={error}
      onDismiss={busy ? () => {} : onDone}
      dirty={ops.length > 0 || pending.length > 0 || Boolean(naming?.trim())}
      initialFocusId={searchable ? SEARCH_ID : BODY_ID}
      actions={
        <>
          <Button variant="invisible" onClick={onDone} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={ops.length === 0 || busy}
            disabledReason={ops.length === 0 ? 'Tick or untick a space first.' : undefined}
            onClick={() => void submit()}
          >
            {busy ? 'Saving…' : ops.length === 0 ? idle : changeLabel(ops, nameOf)}
          </Button>
        </>
      }
    >
      <div className="space-picker" id={BODY_ID} tabIndex={-1}>
        {searchable && (
          <ListSearch
            id={SEARCH_ID}
            count={options.length}
            noun={{ one: 'space', other: 'spaces' }}
            value={term}
            onChange={setTerm}
          />
        )}
        {spaces.isPending ? (
          <StateView state="loading" message="Loading spaces…" />
        ) : spaces.isError ? (
          <StateView
            state="failed"
            message="Spaces couldn’t be loaded."
            action={
              <Button variant="secondary" onClick={() => void spaces.refetch()}>
                Try again
              </Button>
            }
          />
        ) : (
          <div className="space-picker__scroll">
            {term && shown.length === 0 && (
              <p className="space-picker__none">No space matches “{term}”.</p>
            )}
            {group('Already in', held)}
            {group('Other spaces', others)}
            {naming === null ? (
              <div className="space-picker__new">
                <Button
                  variant="invisible"
                  size="small"
                  disabled={busy}
                  onClick={() => setNaming(term)}
                >
                  <Plus aria-hidden size={14} />
                  {term ? `New space “${term}”` : 'New space'}
                </Button>
              </div>
            ) : (
              <form
                className="space-picker__create"
                onSubmit={(event) => {
                  event.preventDefault()
                  create()
                }}
              >
                <TextInput
                  id={nameId}
                  aria-label="New space name"
                  placeholder="Name the space"
                  value={naming}
                  autoFocus
                  maxLength={500}
                  onValueChange={setNaming}
                />
                <Button
                  type="submit"
                  variant="secondary"
                  disabledReason={naming.trim() ? undefined : 'Type a name first.'}
                >
                  Add
                </Button>
                <Button
                  type="button"
                  variant="invisible"
                  aria-label="Don’t make a space"
                  onClick={() => setNaming(null)}
                >
                  <X aria-hidden size={14} />
                </Button>
              </form>
            )}
          </div>
        )}
        <p className="space-picker__note">
          Adding or removing doesn’t change who can open {single ? 'it' : 'them'}.
        </p>
      </div>
    </DialogShell>
  )
}
