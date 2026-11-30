import { retryWhileServerIsAway } from '../../api/queryClient'
import { useMutation, useQuery } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { toast, type ToastKind } from '../../patterns/toast'
import type { AgentsListApi } from './api'

export const AGENTS_INDEX_KEY = ['agents-index'] as const

export interface RunStopping {
  enabled: boolean
  offText: string
}

export function stopOffText(isAdmin: boolean): string {
  return isAdmin ? 'Stopping runs is turned off in Server config.' : 'Ask an admin to stop it.'
}

export function useRunStopping(client: AgentsListApi): RunStopping {
  const index = useQuery({
    queryKey: AGENTS_INDEX_KEY,
    queryFn: client.index,
    retry: retryWhileServerIsAway,
  })
  return {
    enabled: index.isError || index.data?.run_cancel_enabled === true,
    offText: stopOffText(index.data?.is_admin ?? false),
  }
}

export interface StopFailure {
  text: string
  kind: ToastKind
  finished: boolean
}

function errorCode(e: Error): unknown {
  if (!(e instanceof ApiError) || !e.detail || typeof e.detail !== 'object') return null
  return (e.detail as { code?: unknown }).code
}

export function stopFailure(e: Error): StopFailure {
  const code = errorCode(e)
  if (code === 'run_already_finished')
    return { text: 'It already finished.', kind: 'info', finished: true }
  if (code === 'feature_disabled')
    return {
      text: 'Stopping runs is turned off on this instance. Ask an admin to stop it.',
      kind: 'warning',
      finished: false,
    }
  if (e instanceof ApiError && e.status === 404)
    return {
      text: 'Could not stop the run. It is gone, or it isn’t yours to stop.',
      kind: 'error',
      finished: false,
    }
  return { text: 'Could not stop the run. Try again in a moment.', kind: 'error', finished: false }
}

export function useStopRun(client: AgentsListApi, onChanged: () => void, onStopped?: () => void) {
  return useMutation({
    mutationFn: (runId: string) => client.stopRun(runId),
    onSuccess: () => {
      toast('Stopping the run. It ends at its next safe point.', 'success')
      onStopped?.()
      onChanged()
    },
    onError: (e: Error) => {
      const failure = stopFailure(e)
      toast(failure.text, failure.kind)
      if (failure.finished) onChanged()
    },
  })
}
