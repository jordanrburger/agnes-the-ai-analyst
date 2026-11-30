import { Button, ButtonInline } from '@keboola/design'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import type { components } from '../../api/schema'
import { ConfirmAction, DialogShell, StatusMark } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import type { AskAnswer } from '../ask-dock/useAskThread'
import { errorCode, errorStatus } from '../chat/api'

export type WorkingCopy = components['schemas']['WorkingCopyRead']
export type WorkingCopyTurn = components['schemas']['WorkingCopyTurn']
type PublishResult = components['schemas']['WorkingCopyPublishResult']

export const workingCopyKey = (id: string) => ['artifact-viewer', id, 'working-copy'] as const

const call = async <T,>(
  p: Promise<{ data?: unknown; error?: unknown; response: Response }>,
): Promise<T> => {
  const { data, error, response } = await p
  if (error !== undefined || !response.ok)
    throw new ApiError(`Request failed (HTTP ${response.status})`, response.status, [], error)
  return data as T
}

export function workingCopyApi(api: ApiClient, id: string) {
  const path = { params: { path: { artifact_id: id } } }
  return {
    get: async (): Promise<WorkingCopy | null> => {
      try {
        return await call<WorkingCopy>(api.GET('/api/artifacts/{artifact_id}/working-copy', path))
      } catch (error) {
        if (errorStatus(error) === 404) return null
        throw error
      }
    },
    discard: () => call<void>(api.DELETE('/api/artifacts/{artifact_id}/working-copy', path)),
    publish: (copyId: string, expected: number, overwrite: boolean) =>
      call<PublishResult>(
        api.POST('/api/artifacts/{artifact_id}/working-copy/publish', {
          ...path,
          body: { expected_revision: expected, overwrite, working_copy_id: copyId },
        }),
      ),
    restore: (revision: number, expected: number, only?: number, copyId?: string) =>
      call<unknown>(
        api.POST('/api/artifacts/{artifact_id}/working-copy/restore', {
          ...path,
          body: {
            revision,
            expected_revision: expected,
            ...(only ? { only } : {}),
            ...(copyId ? { working_copy_id: copyId } : {}),
          },
        }),
      ),
    previewUrl: async (copyId: string, revision: number, vs: number | null) =>
      (
        await call<{ url: string }>(
          api.POST('/api/artifacts/working-copies/{working_copy_id}/preview-code', {
            params: { path: { working_copy_id: copyId } },
            body: { revision, vs_revision: vs },
          }),
        )
      ).url,
  }
}

export type WorkingCopyApi = ReturnType<typeof workingCopyApi>

export function useWorkingCopy(api: ApiClient, id: string, enabled: boolean) {
  const client = useMemo(() => workingCopyApi(api, id), [api, id])
  const query = useQuery({
    queryKey: workingCopyKey(id),
    queryFn: client.get,
    enabled,
    refetchOnWindowFocus: true,
    refetchInterval: (q) => (q.state.data ? WATCH_MS : false),
  })
  const kept = enabled ? (query.data ?? null) : null
  return { client, query, kept, copy: kept?.has_changes === false ? null : kept }
}

const WATCH_MS = 45_000

export const headOf = (copy: WorkingCopy) => copy.head_version ?? copy.base_version
export const readersSee = (copy: WorkingCopy) => copy.readers_see_version ?? headOf(copy)
export const nextVersion = (copy: WorkingCopy) => headOf(copy) + 1
export const movedOn = (copy: WorkingCopy) => copy.stale || headOf(copy) > copy.base_version

export function changesOf(copy: WorkingCopy | null): { text: number; formatting: number } {
  const changes = copy?.changes
  return { text: changes?.text ?? 0, formatting: changes?.formatting ?? 0 }
}

export function changeWords(text: number | null, formatting: number): string | null {
  const parts = [
    text ? pluralize(text, 'change') : null,
    formatting ? pluralize(formatting, 'formatting change') : null,
  ].filter(Boolean)
  return parts.length ? parts.join(' and ') : null
}

const LISTED = 5
const PART_MAX = 40

const clip = (text: string) => {
  const flat = text.split(/\s+/).filter(Boolean).join(' ')
  if (flat.length <= PART_MAX) return flat
  const cut = flat.slice(0, PART_MAX)
  const space = cut.lastIndexOf(' ')
  return `${(space > PART_MAX / 2 ? cut.slice(0, space) : cut).trimEnd()}\u2026`
}

export function changeLines(copy: WorkingCopy): string[] {
  const { text, formatting } = changesOf(copy)
  const lines = (copy.changes?.items ?? []).slice(0, LISTED).map((item) => {
    if (!item.old) return `Added \u201c${clip(item.new)}\u201d`
    if (!item.new) return `Removed \u201c${clip(item.old)}\u201d`
    return `Changed \u201c${clip(item.old)}\u201d to \u201c${clip(item.new)}\u201d`
  })
  const more = Math.max(0, text - lines.length)
  if (more) lines.push(`and ${more} more`)
  if (formatting) lines.push(pluralize(formatting, 'formatting change'))
  return lines
}

const HAS_PAGES = 'This page has unpublished draft pages. Publish from the editor.'

export function copyError(error: unknown): string {
  const code = errorCode(error)
  if (code === 'working_copy_has_pages') return HAS_PAGES
  if (code === 'working_copy_revision_mismatch' || code === 'working_copy_changed_since')
    return 'The page changed a moment ago. Try again.'
  return humanError(error)
}

export interface Publisher {
  who: string
  when: string
}

export interface CopyEditor {
  status: string | null
  publish: () => void
  discard: () => void
  rebase: () => void
}

export interface WorkingCopyToolsProps {
  copy: WorkingCopy | null
  client: WorkingCopyApi
  brand: string
  publisher?: (version: number) => Publisher | null
  onPublished: (version: number) => void
  onDiscarded: () => void
  onStale: () => void
  onSeeChanges?: (from: number, to: number) => void
  onRebase?: () => void
  changeCount?: number | null
  editor?: CopyEditor | null
  pending?: string | null
  onlyYou?: boolean
}

export function useWorkingCopyTools({
  copy,
  client,
  publisher,
  onPublished,
  onDiscarded,
  onStale,
  onSeeChanges,
  onRebase,
  changeCount = null,
  editor = null,
  pending = null,
  onlyYou = false,
}: WorkingCopyToolsProps) {
  const [confirm, setConfirm] = useState<'publish' | 'discard' | 'stale' | null>(null)
  const publish = useMutation({
    mutationFn: (overwrite: boolean) =>
      client.publish(copy?.id ?? '', copy?.revision ?? 0, overwrite),
    onSuccess: (result) => {
      setConfirm(null)
      toast.success(`Published as v${result.published_version}`)
      onPublished(result.published_version)
    },
    onError: (error) => {
      if (errorCode(error) === 'working_copy_stale') {
        setConfirm('stale')
        onStale()
      } else toast.error(copyError(error))
    },
  })
  const discard = useMutation({
    mutationFn: client.discard,
    onSuccess: () => {
      setConfirm(null)
      toast.success('Unpublished changes discarded')
      onDiscarded()
    },
    onError: (error) => toast.error(copyError(error)),
  })
  const status = (
    <span role="status" aria-live="polite" className="tw:contents">
      <StatusMark
        tone="unpublished"
        label={editor?.status ? `Unpublished changes · ${editor.status}` : undefined}
      />
    </span>
  )
  if (!copy) return { node: editor?.status ? status : null, compact: () => null, dialogs: null }
  const head = headOf(copy)
  const next = nextVersion(copy)
  const publishLabel = `Publish v${next}`
  const inEditor = editor && copy.kind === 'markdown' ? editor : null
  const startPublish = () => {
    if (inEditor) inEditor.publish()
    else if (movedOn(copy)) setConfirm('stale')
    else setConfirm('publish')
  }
  const startDiscard = () => (inEditor ? inEditor.discard() : setConfirm('discard'))
  const rebase = inEditor ? inEditor.rebase : onRebase
  const publishButton = (
    <Button
      type="button"
      size="small"
      isLoading={publish.isPending}
      disabled={pending !== null}
      disabledReason={pending ?? undefined}
      onClick={startPublish}
    >
      {publishLabel}
    </Button>
  )
  const discardButton = (
    <Button
      type="button"
      variant="invisible"
      size="small"
      disabled={pending !== null}
      disabledReason={pending ?? undefined}
      onClick={startDiscard}
    >
      Discard
    </Button>
  )
  const node = (
    <>
      {status}
      {discardButton}
      {publishButton}
    </>
  )
  const compact = (second?: ReactNode) => (
    <div className="copy-bar" role="group" aria-label="Unpublished changes">
      {status}
      <span className="copy-bar__actions">
        {second ?? discardButton}
        {publishButton}
      </span>
    </div>
  )
  const by = publisher?.(head) ?? null
  const counted = changeWords(changeCount, changesOf(copy).formatting)
  const listed = changeLines(copy)
  const dialogs = (
    <>
      <ConfirmAction
        open={confirm === 'publish'}
        tone="primary"
        title={`Publish v${next}?`}
        body={`${onlyYou ? `Only you can open this page, so nobody else sees v${next} until you share it.` : `Readers will see v${next} with your changes.`}${counted ? ` ${counted} since v${copy.base_version}.` : ''}`}
        confirmLabel={publishLabel}
        busyLabel="Publishing…"
        busy={publish.isPending}
        confirmDisabled={pending !== null}
        confirmDisabledReason={pending ?? undefined}
        onCancel={() => setConfirm(null)}
        onConfirm={() => publish.mutate(false)}
      >
        {listed.length > 0 && (
          <ul className="tw:m-0 tw:pl-5 tw:text-sm">
            {listed.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        )}
      </ConfirmAction>
      <ConfirmAction
        open={confirm === 'discard'}
        title="Discard unpublished changes?"
        body={`${counted ? `${counted} since v${copy.base_version} will be lost.` : `Unpublished changes since v${copy.base_version} will be lost.`} ${onlyYou ? `The page goes back to v${readersSee(copy)}.` : `Readers keep seeing v${readersSee(copy)}.`}`}
        confirmLabel="Discard"
        busyLabel="Discarding…"
        busy={discard.isPending}
        confirmDisabled={pending !== null}
        confirmDisabledReason={pending ?? undefined}
        onCancel={() => setConfirm(null)}
        onConfirm={() => discard.mutate()}
      >
        {listed.length > 0 && (
          <ul className="tw:m-0 tw:pl-5 tw:text-sm">
            {listed.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        )}
      </ConfirmAction>
      <DialogShell
        open={confirm === 'stale'}
        title={`v${head} was published while you were editing`}
        body={`${by ? `${by.who} published v${head}${by.when ? ` ${by.when}` : ''}. ` : ''}Your unpublished changes start from v${copy.base_version}. ${copy.kind === 'markdown' ? `Open them in the editor to bring in what changed in v${head}, then publish.` : `Publishing anyway makes them v${nextVersion(copy)}, and what changed in v${head} won’t show any more.`}`}
        onDismiss={() => setConfirm(null)}
        actions={
          <>
            <Button type="button" variant="invisible" onClick={() => setConfirm(null)}>
              Cancel
            </Button>
            {onSeeChanges && (
              <Button
                type="button"
                variant="secondary"
                onClick={() => {
                  setConfirm(null)
                  onSeeChanges(copy.base_version, head)
                }}
              >
                See what changed
              </Button>
            )}
            {copy.kind === 'markdown' ? (
              rebase && (
                <Button
                  type="button"
                  onClick={() => {
                    setConfirm(null)
                    rebase()
                  }}
                >
                  Open in the editor
                </Button>
              )
            ) : (
              <Button
                type="button"
                variant="danger"
                disabled={publish.isPending || pending !== null}
                disabledReason={pending ?? undefined}
                onClick={() => publish.mutate(true)}
              >
                {publish.isPending ? 'Publishing…' : 'Publish anyway'}
              </Button>
            )}
          </>
        }
      >
        <p className="tw:m-0 tw:text-sm">
          <ButtonInline onClick={startDiscard}>Discard unpublished changes</ButtonInline>
          {` to start again from v${head}.`}
        </p>
      </DialogShell>
    </>
  )
  return { node, compact, dialogs }
}

export function WorkingCopyTools(props: WorkingCopyToolsProps & { copy: WorkingCopy }) {
  const tools = useWorkingCopyTools(props)
  return (
    <>
      {tools.node}
      {tools.dialogs}
    </>
  )
}

const TURN_RETRY_MS = [600, 1500, 3000]

export async function refetchForTurn(
  refetch: () => Promise<{ data?: WorkingCopy | null }>,
  turnId: string | null,
  wait: (ms: number) => Promise<void> = (ms) => new Promise((done) => setTimeout(done, ms)),
): Promise<WorkingCopyTurn | null> {
  for (let attempt = 0; attempt <= TURN_RETRY_MS.length; attempt++) {
    if (attempt > 0) await wait(TURN_RETRY_MS[attempt - 1] ?? 0)
    const result = await refetch()
    if (!turnId) return null
    const turn = result.data?.turns.find((t) => t.turn_id === turnId)
    if (turn) return turn
  }
  return null
}

export function undoneBy(copy: WorkingCopy, turn: WorkingCopyTurn): boolean {
  return copy.revisions.some(
    (r) =>
      r.undid === turn.after_revision ||
      (r.restored_from === turn.before_revision && r.revision > turn.after_revision),
  )
}

export function effectiveRevision(copy: WorkingCopy): number {
  let at = copy.revision
  for (let step = 0; step <= copy.revisions.length; step++) {
    const row = copy.revisions.find((r) => r.revision === at)
    const from = row?.restored_from
    if (from == null) return at
    const undoes = copy.turns.some((t) => t.before_revision === from && t.after_revision < at)
    if (!undoes) return at
    at = from
  }
  return at
}

export function turnFates(
  copy: WorkingCopy | null,
  outcome: { published: number } | 'discarded',
): Record<string, string> {
  const fates: Record<string, string> = {}
  for (const turn of copy?.turns ?? []) {
    if (!turn.turn_id) continue
    const undone = undoneBy(copy!, turn)
    fates[turn.turn_id] =
      outcome === 'discarded'
        ? undone
          ? 'Undone'
          : 'Discarded'
        : undone
          ? 'Undone · not published'
          : `Published in v${outcome.published}`
  }
  return fates
}

function changeLabel(copy: WorkingCopy, turn: WorkingCopyTurn): string {
  const summary = copy.revisions.find((r) => r.revision === turn.after_revision)?.summary ?? ''
  const said = summary.replace(SAVED_PRIVATELY, '').trim().replace(/\.$/, '')
  return said && said.length <= 90 ? said : 'Changed'
}

export const OWN_EDITS = 'You changed the page after this. Undo your own edits first.'
export const NEWER_FIRST = 'Undo the newer change first.'
export const SAME_TEXT = 'Undo the newer change first. It edits the same text.'

export function undoBlocked(
  copy: WorkingCopy,
  turn: WorkingCopyTurn,
  brand: string,
): string | undefined {
  if (!turn.clean)
    return `${brand} changed the page in more than one step here, so it can’t be undone on its own.`
  if (effectiveRevision(copy) === turn.after_revision) return undefined
  if (copy.kind === 'html') return turn.undoable === false ? SAME_TEXT : undefined
  const newer = copy.turns.some((t) => t.after_revision > turn.after_revision && !undoneBy(copy, t))
  return newer ? NEWER_FIRST : OWN_EDITS
}

class UndoRefused extends Error {}

const SAVED_PRIVATELY = /Only you see this until you publish\./

const CHANGED_SINCE = new Set(['working_copy_changed_since', 'working_copy_revision_mismatch'])

export function AnswerEdits({
  answer,
  copy,
  client,
  brand,
  onRestored,
  hold,
  past = false,
  fate,
}: {
  answer: AskAnswer
  copy: WorkingCopy | null
  client: WorkingCopyApi
  brand: string
  onRestored: () => void
  hold?: (work: (revision: number) => Promise<unknown>) => Promise<unknown>
  past?: boolean
  fate?: string
}) {
  const turn = copy?.turns.find((t) => t.turn_id === answer.turnId)
  const [refusal, setRefusal] = useState<string | null>(null)
  const restore = useMutation({
    mutationFn: (target: WorkingCopyTurn) => {
      const run = async (saved: number | null) => {
        const fresh = await client.get()
        const why = !fresh
          ? OWN_EDITS
          : saved !== null && fresh.revision !== saved
            ? OWN_EDITS
            : undoBlocked(fresh, target, brand)
        if (why || !fresh) throw new UndoRefused(why ?? OWN_EDITS)
        const latest = effectiveRevision(fresh) === target.after_revision
        return latest
          ? client.restore(target.before_revision, fresh.revision, undefined, copy?.id ?? fresh.id)
          : client.restore(
              target.before_revision,
              fresh.revision,
              target.after_revision,
              copy?.id ?? fresh.id,
            )
      }
      return hold ? hold((revision) => run(revision)) : run(null)
    },
    meta: { success: { inPlace: true } },
    onMutate: () => setRefusal(null),
    onSuccess: onRestored,
    onError: (error) => {
      if (errorCode(error) === 'working_copy_undo_overlaps') {
        setRefusal(SAME_TEXT)
        onRestored()
      } else if (error instanceof UndoRefused || CHANGED_SINCE.has(errorCode(error))) {
        setRefusal(error instanceof UndoRefused ? error.message : OWN_EDITS)
        onRestored()
      } else toast.error(humanError(error))
    },
  })
  if (!turn)
    return fate ? (
      <p className="ask-answer__note">{fate}</p>
    ) : past && SAVED_PRIVATELY.test(answer.text) ? (
      <p className="ask-answer__note">Published or discarded</p>
    ) : null
  if (!copy) return null
  if (undoneBy(copy, turn)) return <p className="ask-answer__note">Undone</p>
  const reason = undoBlocked(copy, turn, brand)
  return (
    <div className="ask-answer__edits" role="group" aria-label="This change">
      <span className="ask-answer__note">{changeLabel(copy, turn)}</span>
      <Button
        type="button"
        variant="secondary"
        size="small"
        isLoading={restore.isPending}
        disabled={reason !== undefined}
        disabledReason={reason}
        onClick={() => restore.mutate(turn)}
      >
        Undo
      </Button>
      {refusal ? (
        <p className="ask-answer__note" role="alert">
          {refusal}
        </p>
      ) : reason === OWN_EDITS || reason === SAME_TEXT ? (
        <p className="ask-answer__note">{reason}</p>
      ) : null}
    </div>
  )
}
