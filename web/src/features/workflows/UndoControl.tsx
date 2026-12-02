import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import type { ApiClient } from '../../api/client'
import { IconButton, Note } from '../../patterns'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { headVersion } from './designer'
import { workflowError } from './errors'
import { ALL_OF, SHOW_KEY } from './keys'
import type { WorkflowShow } from './types'

const STALE = 'Someone saved a newer version; look at it before going back.'

interface Problem {
  code: string
  path: string
  message: string
}

function problemsOf(error: unknown): Problem[] {
  if (!(error instanceof ApiError) || error.status !== 422) return []
  const detail = error.detail as { errors?: unknown } | undefined
  return Array.isArray(detail?.errors) ? (detail.errors as Problem[]) : []
}

export function UndoControl({
  api,
  show,
  onRestored,
}: {
  api: ApiClient
  show: WorkflowShow
  onRestored?: (version: number) => void
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const [notice, setNotice] = useState<{ text: string; problems: Problem[] } | null>(null)
  const id = show.artifact_id
  const target = show.undo_target
  const head = headVersion(show)

  const refetch = () => {
    void queryClient.invalidateQueries({ queryKey: SHOW_KEY(id) })
    void queryClient.invalidateQueries({ queryKey: [...ALL_OF(id), 'version'] })
  }
  const restore = useMutation({
    mutationFn: ({ version, base }: { version: number; base: number }) =>
      client.restore(id, version, base),
    onSuccess: (saved, { version }) => {
      setNotice(null)
      toast.success(`Version ${version} restored as version ${saved.version_number}`)
      refetch()
      onRestored?.(saved.version_number)
    },
    onError: (error: unknown) => {
      refetch()
      if (error instanceof ApiError && error.status === 409) {
        setNotice({ text: STALE, problems: [] })
        return
      }
      const problems = problemsOf(error)
      setNotice({
        text:
          problems.length > 0
            ? 'That version no longer passes the checks, so nothing was saved:'
            : workflowError(error),
        problems,
      })
    },
  })

  if (target === null || target === undefined || head === null) return null
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <div>
        <IconButton
          variant="secondary"
          label={`Saves version ${target}'s definition as a new version. The active version does not change.`}
          disabled={restore.isPending}
          onClick={() => {
            setNotice(null)
            restore.mutate({ version: target, base: head })
          }}
        >
          {restore.isPending ? 'Restoring…' : `Restore version ${target}`}
        </IconButton>
      </div>
      {notice && (
        <Note tone="warn">
          {notice.text}
          {notice.problems.length > 0 && (
            <ul>
              {notice.problems.map((problem) => (
                <li key={`${problem.code}:${problem.path}`}>
                  {problem.path ? `${problem.path}: ` : ''}
                  {problem.message}
                </li>
              ))}
            </ul>
          )}
        </Note>
      )}
    </div>
  )
}
