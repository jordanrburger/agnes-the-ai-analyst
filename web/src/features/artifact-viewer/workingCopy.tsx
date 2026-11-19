import { Button } from '@keboola/design'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import type { components } from '../../api/schema'
import { ConfirmAction, StatusMark, type OverflowMenuItem } from '../../patterns'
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
    publish: (expected: number, overwrite: boolean) =>
      call<PublishResult>(
        api.POST('/api/artifacts/{artifact_id}/working-copy/publish', {
          ...path,
          body: { expected_revision: expected, overwrite },
        }),
      ),
    restore: (revision: number, expected: number) =>
      call<unknown>(
        api.POST('/api/artifacts/{artifact_id}/working-copy/restore', {
          ...path,
          body: { revision, expected_revision: expected },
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
  const query = useQuery({ queryKey: workingCopyKey(id), queryFn: client.get, enabled })
  return { client, query, copy: enabled ? (query.data ?? null) : null }
}

export const nextVersion = (copy: WorkingCopy) => (copy.head_version ?? copy.base_version) + 1

export interface WorkingCopyToolsProps {
  copy: WorkingCopy | null
  client: WorkingCopyApi
  brand: string
  onPublished: (version: number) => void
  onDiscarded: () => void
  onStale: () => void
}

export function useWorkingCopyTools({
  copy,
  client,
  brand,
  onPublished,
  onDiscarded,
  onStale,
}: WorkingCopyToolsProps) {
  const [confirm, setConfirm] = useState<'discard' | 'stale' | null>(null)
  const publish = useMutation({
    mutationFn: (overwrite: boolean) => client.publish(copy?.revision ?? 0, overwrite),
    onSuccess: (result) => {
      setConfirm(null)
      toast.success(`Published as v${result.published_version}`)
      onPublished(result.published_version)
    },
    onError: (error) => {
      if (errorCode(error) === 'working_copy_stale') {
        setConfirm('stale')
        onStale()
      } else toast.error(humanError(error))
    },
  })
  const discard = useMutation({
    mutationFn: client.discard,
    onSuccess: () => {
      setConfirm(null)
      toast.success('Unpublished changes discarded')
      onDiscarded()
    },
    onError: (error) => toast.error(humanError(error)),
  })
  if (!copy) return { node: null, menu: [] }
  const head = copy.head_version ?? copy.base_version
  const changes = copy.turns.length || copy.revisions.length
  const publishLabel = `Publish v${nextVersion(copy)}`
  const node = (
    <>
      <StatusMark tone="unpublished" />
      <Button type="button" variant="invisible" size="small" onClick={() => setConfirm('discard')}>
        Discard
      </Button>
      <Button
        type="button"
        size="small"
        isLoading={publish.isPending}
        onClick={() => publish.mutate(false)}
      >
        {publishLabel}
      </Button>
      <ConfirmAction
        open={confirm === 'discard'}
        title="Discard your unpublished changes?"
        body={`${pluralize(changes, 'change', 'changes')} ${brand} made since v${copy.base_version} will be lost. Readers keep seeing v${head}.`}
        confirmLabel="Discard"
        busyLabel="Discarding…"
        busy={discard.isPending}
        onCancel={() => setConfirm(null)}
        onConfirm={() => discard.mutate()}
      />
      <ConfirmAction
        open={confirm === 'stale'}
        title={`v${head} was published while you were editing`}
        body={`Publishing anyway replaces what v${head} shows with your copy. You can discard your copy instead and start again from v${head}.`}
        confirmLabel="Publish anyway"
        busyLabel="Publishing…"
        busy={publish.isPending}
        onCancel={() => setConfirm(null)}
        onConfirm={() => publish.mutate(true)}
      >
        <Button
          type="button"
          variant="secondary"
          size="small"
          onClick={() => setConfirm('discard')}
        >
          Discard instead
        </Button>
      </ConfirmAction>
    </>
  )
  const menu: OverflowMenuItem[] = [
    { label: publishLabel, onSelect: () => publish.mutate(false), disabled: publish.isPending },
    { label: 'Discard unpublished changes', onSelect: () => setConfirm('discard') },
  ]
  return { node, menu }
}

export function WorkingCopyTools(props: WorkingCopyToolsProps & { copy: WorkingCopy }) {
  return useWorkingCopyTools(props).node
}

export function undoneBy(copy: WorkingCopy, turn: WorkingCopyTurn): boolean {
  return copy.revisions.some(
    (r) => r.restored_from === turn.before_revision && r.revision > turn.after_revision,
  )
}

export function AnswerEdits({
  answer,
  copy,
  client,
  brand,
  onRestored,
}: {
  answer: AskAnswer
  copy: WorkingCopy | null
  client: WorkingCopyApi
  brand: string
  onRestored: () => void
}) {
  const [kept, setKept] = useState(false)
  const turn = copy?.turns.find((t) => t.turn_id === answer.turnId)
  const restore = useMutation({
    mutationFn: (t: WorkingCopyTurn) => client.restore(t.before_revision, t.after_revision),
    meta: { success: { inPlace: true } },
    onSuccess: onRestored,
    onError: (error) => toast.error(humanError(error)),
  })
  if (!copy || !turn || kept) return null
  if (undoneBy(copy, turn)) return <p className="ask-answer__note">Undone</p>
  const reason = !turn.clean
    ? `${brand} changed the page in more than one step here, so it can’t be undone on its own.`
    : copy.revision !== turn.after_revision
      ? 'A later answer changed the page too. Undo that one first.'
      : undefined
  return (
    <div className="ask-answer__edits" role="group" aria-label="This change">
      <Button type="button" variant="secondary" size="small" onClick={() => setKept(true)}>
        Keep
      </Button>
      <Button
        type="button"
        variant="invisible"
        size="small"
        isLoading={restore.isPending}
        disabled={reason !== undefined}
        disabledReason={reason}
        onClick={() => restore.mutate(turn)}
      >
        Undo
      </Button>
    </div>
  )
}
