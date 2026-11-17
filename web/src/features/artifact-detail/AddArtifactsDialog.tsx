import { Button, Checkbox } from '@keboola/design'
import { FolderIcon } from '@keboola/design/icons'
import { useInfiniteQuery } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { DialogShell, KindTile, ListSearch, StateView } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { toast } from '../../patterns/toast'
import type { ArtifactDetailApi } from './api'
import type { SpaceItem } from '../artifact-editor/api'

const SEARCH_ID = 'add-artifacts-search'
const BODY_ID = 'add-artifacts-body'

export interface MemberOp {
  id: string
  title: string
  op: 'add' | 'remove'
  position?: number | null
  group_label?: string | null
}

interface Candidate {
  id: string
  title: string
  isSpace: boolean
}

export function addArtifactsLabel(ops: readonly MemberOp[], hasMembers: boolean): string {
  const adds = ops.filter((each) => each.op === 'add').length
  const removes = ops.length - adds
  if (adds && removes) return `Add ${pluralize(adds, 'artifact')} · remove ${removes}`
  if (adds) return `Add ${pluralize(adds, 'artifact')}`
  if (removes) return `Remove ${pluralize(removes, 'artifact')}`
  return hasMembers ? 'No changes' : 'Add artifacts'
}

export function addArtifactsDone(ops: readonly MemberOp[], spaceTitle: string): string {
  const adds = ops.filter((each) => each.op === 'add')
  const removes = ops.filter((each) => each.op === 'remove')
  const name = (list: MemberOp[]) =>
    list.length === 1 ? `“${list[0]?.title}”` : pluralize(list.length, 'artifact')
  if (adds.length && removes.length) return `Updated ${spaceTitle}`
  if (adds.length) return `Added ${name(adds)} to ${spaceTitle}`
  return `Removed ${name(removes)} from ${spaceTitle}`
}

export async function applyMemberOps(
  client: ArtifactDetailApi,
  spaceId: string,
  ops: readonly MemberOp[],
) {
  const done: MemberOp[] = []
  for (const each of ops) {
    try {
      if (each.op === 'add')
        await client.addSpaceMember(spaceId, each.id, {
          position: each.position ?? null,
          group_label: each.group_label ?? null,
        })
      else await client.removeSpaceMember(spaceId, each.id)
      done.push(each)
    } catch (failure) {
      return { done, failed: each, failure }
    }
  }
  return { done, failed: null, failure: null }
}

export function undoOps(ops: readonly MemberOp[]): MemberOp[] {
  return [...ops].reverse().map((each) => ({
    ...each,
    op: each.op === 'add' ? ('remove' as const) : ('add' as const),
  }))
}

export function offerUndo(
  client: ArtifactDetailApi,
  spaceId: string,
  message: string,
  ops: readonly MemberOp[],
  refresh: () => Promise<unknown>,
) {
  toast.success(message, {
    action: {
      label: 'Undo',
      onClick: () => {
        void applyMemberOps(client, spaceId, undoOps(ops)).then(async (undo) => {
          await refresh()
          if (undo.failed) toast.error('Couldn’t undo every change. Check the space.')
          else toast.success('Undone')
        })
      },
    },
  })
}

function useDebounced(value: string, delay = 250) {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return settled
}

export function AddArtifactsDialog({
  client,
  spaceId,
  spaceTitle,
  members,
  locked,
  inside,
  checking = false,
  onApplied,
  onDone,
}: {
  client: ArtifactDetailApi
  spaceId: string
  spaceTitle: string
  members: readonly SpaceItem[]
  locked: number
  inside: ReadonlySet<string>
  checking?: boolean
  onApplied: () => Promise<unknown>
  onDone: () => void
}) {
  const [term, setTerm] = useState('')
  const query = useDebounced(term.trim())
  const [desired, setDesired] = useState<Record<string, boolean>>({})
  const [picked, setPicked] = useState<Record<string, Candidate>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()
  const [applied, setApplied] = useState<MemberOp[]>([])
  const memberIds = new Set(members.map((member) => member.id))
  const results = useInfiniteQuery({
    queryKey: ['artifact-detail', spaceId, 'add-artifacts', query],
    queryFn: ({ pageParam }) => client.searchSpaceCandidates(query, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) => last.nextOffset ?? undefined,
    placeholderData: (previous) => previous,
  })
  const found: Candidate[] = (results.data?.pages ?? [])
    .flatMap((page) => page.items)
    .filter((item) => item.id !== spaceId && !memberIds.has(item.id))
    .map((item) => ({ id: item.id, title: item.name, isSpace: item.isSpace }))
  const others = [
    ...Object.values(picked).filter(
      (item) => desired[item.id] && !found.some((each) => each.id === item.id),
    ),
    ...found,
  ]
  const shownMembers = members.filter((member) => matchesAllTerms(member.title, term))
  const ops: MemberOp[] = [
    ...members
      .filter((member) => desired[member.id] === false)
      .map((member) => ({
        id: member.id,
        title: member.title,
        op: 'remove' as const,
        position: member.position,
        group_label: member.group_label,
      })),
    ...Object.values(picked)
      .filter((item) => desired[item.id] === true)
      .map((item) => ({ id: item.id, title: item.title, op: 'add' as const })),
  ]

  const toggle = (item: Candidate, member: boolean) => {
    if (!member) setPicked((now) => ({ ...now, [item.id]: item }))
    setDesired((now) => {
      const next = { ...now, [item.id]: !(now[item.id] ?? member) }
      if (next[item.id] === member) delete next[item.id]
      return next
    })
  }

  const submit = async () => {
    setBusy(true)
    setError(undefined)
    const result = await applyMemberOps(client, spaceId, ops)
    const saved = [...applied, ...result.done]
    await onApplied()
    setBusy(false)
    if (result.failed) {
      setApplied(saved)
      const verb = result.failed.op === 'add' ? 'add' : 'remove'
      const reason = result.failure instanceof Error ? result.failure.message : ''
      const kept = result.done.length ? ' Your other changes were saved.' : ''
      setDesired((now) => {
        const next = { ...now }
        for (const each of result.done) delete next[each.id]
        return next
      })
      setError(`Couldn’t ${verb} “${result.failed.title}”. ${reason}${kept}`.trim())
      return
    }
    offerUndo(client, spaceId, addArtifactsDone(saved, spaceTitle), saved, onApplied)
    onDone()
  }

  const row = (item: Candidate, member: boolean) => {
    const loop = !member && (inside.has(item.id) || (checking && item.isSpace))
    const on = desired[item.id] ?? member
    const meta = loop
      ? inside.has(item.id)
        ? 'Already inside this one'
        : 'Checking…'
      : on !== member
        ? on
          ? 'Will be added'
          : 'Will be removed'
        : null
    return (
      <li key={item.id} className="space-picker__row">
        <Checkbox
          id={`artifact-${item.id}`}
          checked={on && !loop}
          disabled={loop || busy}
          onCheckedChange={() => toggle(item, member)}
        >
          <span className="space-picker__name">
            <KindTile kind="page" size={24}>
              {item.isSpace ? <FolderIcon aria-hidden size={13} /> : undefined}
            </KindTile>
            <span className="space-picker__text">
              <span className="space-picker__title">{item.title || 'Untitled artifact'}</span>
              {meta && (
                <span
                  className={`space-picker__meta${meta === 'Will be removed' ? ' space-picker__meta--remove' : ''}`}
                >
                  {meta}
                </span>
              )}
            </span>
          </span>
        </Checkbox>
      </li>
    )
  }

  const group = (label: string, list: ReactNode[], showLabel: boolean) =>
    list.length === 0 ? null : (
      <div className="space-picker__group" role="group" aria-label={label}>
        {showLabel && <p className="space-picker__label">{label}</p>}
        <ul className="space-picker__list">{list}</ul>
      </div>
    )

  const memberRows = shownMembers.map((member) =>
    row({ id: member.id, title: member.title, isSpace: false }, true),
  )
  const otherRows = others.map((item) => row(item, false))

  return (
    <DialogShell
      open
      title={`Artifacts in ${spaceTitle}`}
      error={error}
      onDismiss={busy ? () => {} : onDone}
      initialFocusId={SEARCH_ID}
      actions={
        <>
          <Button variant="invisible" onClick={onDone} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={ops.length === 0 || busy}
            disabledReason={ops.length === 0 ? 'Tick or untick an artifact first.' : undefined}
            onClick={() => void submit()}
          >
            {busy ? 'Saving…' : addArtifactsLabel(ops, members.length > 0)}
          </Button>
        </>
      }
    >
      <div className="space-picker" id={BODY_ID} tabIndex={-1}>
        <ListSearch
          id={SEARCH_ID}
          count={results.data?.pages[0]?.total ?? 0}
          noun={{ one: 'artifact', other: 'artifacts' }}
          placeholder="Find artifacts"
          value={term}
          onChange={setTerm}
        />
        {results.isError ? (
          <StateView
            state="failed"
            message="Artifacts couldn’t be loaded."
            action={
              <Button variant="secondary" onClick={() => void results.refetch()}>
                Try again
              </Button>
            }
          />
        ) : (
          <div className="space-picker__scroll">
            {group('In this space', memberRows, otherRows.length > 0)}
            {results.isPending ? (
              <StateView state="loading" message="Loading artifacts…" />
            ) : (
              group('Other artifacts', otherRows, memberRows.length > 0)
            )}
            {!results.isPending && memberRows.length === 0 && otherRows.length === 0 && (
              <p className="space-picker__none">
                {term ? `No artifact matches “${term}”.` : 'No artifacts to add yet.'}
              </p>
            )}
            {results.hasNextPage && (
              <div className="space-picker__new">
                <Button
                  variant="invisible"
                  size="small"
                  disabled={results.isFetchingNextPage}
                  onClick={() => void results.fetchNextPage()}
                >
                  {results.isFetchingNextPage ? 'Loading…' : 'Show more'}
                </Button>
              </div>
            )}
          </div>
        )}
        <p className="space-picker__note">
          {locked > 0 && `${pluralize(locked, 'more artifact')} in this space you can’t open. `}
          Adding or removing doesn’t change who can open them.
        </p>
      </div>
    </DialogShell>
  )
}
