import { useQueryClient } from '@tanstack/react-query'
import { createElement, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { KEYS as DETAIL_KEYS } from '../artifact-detail/api'
import { errorText } from '../artifact-viewer/settings/autosave'
import { MarkFinalDialog, type MarkFinalChoice } from './MarkFinalDialog'
import { brainMessage, summarizeBulk, type BrainResult, type MarkFinalTarget } from './types'

export type { MarkFinalTarget } from './types'

interface Options {
  onDone?: (doneIds: string[]) => void
  onCancel?: () => void
  note?: () => string | undefined
}

async function patchFinal(
  api: ApiClient,
  id: string,
  extra: Record<string, unknown>,
): Promise<BrainResult | null> {
  const { data, error, response } = await api.PATCH('/api/artifacts/{artifact_id}', {
    params: { path: { artifact_id: id } },
    body: { status: 'final', ...extra },
  })
  if (error || !response.ok) throw new Error(errorText(error, 'It couldn’t be marked as Final.'))
  return data?.brain ?? null
}

export function useMarkFinal(
  api: ApiClient,
  options: Options = {},
): {
  open: (targets: MarkFinalTarget[], extra?: Record<string, unknown>) => void
  element: ReactNode
} {
  const queryClient = useQueryClient()
  const [targets, setTargets] = useState<MarkFinalTarget[] | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const extraBody = useRef<Record<string, unknown>>({})

  const refresh = async (ids: string[]) => {
    await Promise.all(
      ids.flatMap((id) => [
        queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id] }),
        queryClient.invalidateQueries({ queryKey: DETAIL_KEYS.contentsPages(id) }),
      ]),
    )
  }

  const run = async (list: MarkFinalTarget[], choice: MarkFinalChoice | null) => {
    const single = list.length === 1
    const results: { id: string; brain: BrainResult | null; failed: boolean; reason?: string }[] =
      await Promise.all(
        list.map(async (target) => {
          const extra: Record<string, unknown> = { ...extraBody.current }
          if (choice && list.some((t) => t.canAddToBrain)) {
            extra.brain = choice.brain
            if (single && choice.brain && choice.description.trim() !== '')
              extra.brain_description = choice.description.trim()
          }
          try {
            return { id: target.id, brain: await patchFinal(api, target.id, extra), failed: false }
          } catch (e) {
            return {
              id: target.id,
              brain: null,
              failed: true,
              reason: e instanceof Error ? e.message : undefined,
            }
          }
        }),
      )
    const done = results.filter((r) => !r.failed)
    const failed = results.length - done.length
    await refresh(results.map((r) => r.id))
    if (done.length > 0) options.onDone?.(done.map((r) => r.id))
    if (single) {
      const only = results[0]
      if (!only || only.failed) return only?.reason ?? 'It couldn’t be marked as Final.'
      toast.success(brainMessage(only.brain?.message, 'Marked as Final.'))
      return null
    }
    const description =
      [
        failed > 0 ? `${pluralize(failed, 'artifact')} could not be marked as Final` : '',
        options.note?.() ?? '',
      ]
        .filter(Boolean)
        .join('. ') || undefined
    if (done.length === 0) return 'None of them could be marked as Final.'
    if (choice?.brain) toast.success(summarizeBulk(done.map((r) => r.brain)), { description })
    else toast.success(`${pluralize(done.length, 'artifact')} marked as Final`, { description })
    return null
  }

  const open = (list: MarkFinalTarget[], extra: Record<string, unknown> = {}) => {
    if (list.length === 0) return
    extraBody.current = extra
    if (list.every((t) => !t.brainAvailable)) {
      void run(list, null).then((problem) => {
        if (!problem) return
        toast.error(problem)
        options.onCancel?.()
      })
      return
    }
    setError(null)
    setTargets(list)
  }

  const close = () => {
    setTargets(null)
    setError(null)
    options.onCancel?.()
  }

  const element: ReactNode = targets
    ? createElement(MarkFinalDialog, {
        targets,
        pending,
        error,
        onCancel: close,
        onConfirm: (choice: MarkFinalChoice) => {
          setPending(true)
          setError(null)
          void run(targets, choice)
            .then((problem) => {
              if (problem) setError(problem)
              else setTargets(null)
            })
            .finally(() => setPending(false))
        },
      })
    : null

  return { open, element }
}
