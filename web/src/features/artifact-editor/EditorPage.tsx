import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { StateView } from '../../patterns'
import { editorApi, KEYS, type WorkingCopy } from './api'
import { prepare } from './document'
import { LiveEditor } from './LiveEditor'
import { RefusedView } from './RefusedView'

const SEED_REVISION = 1

export function EditorPage({
  client,
  workingCopyId,
  userId,
}: {
  client: ApiClient
  workingCopyId: string
  userId: string
}) {
  const api = useMemo(() => editorApi(client), [client])
  const navigate = useNavigate()
  const copy = useQuery({
    queryKey: KEYS.copy(workingCopyId),
    queryFn: () => api.get(workingCopyId),
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
    retry: false,
  })

  if (copy.isPending) return <StateView state="loading" message="Opening the editor" />
  if (copy.isError && copy.data === undefined) {
    const missing = copy.error instanceof ApiError && copy.error.status === 404
    return (
      <StateView
        state={missing ? 'not_found' : 'failed'}
        message={
          missing
            ? 'This working copy does not exist, or it belongs to someone else.'
            : 'The editor did not open.'
        }
        action={
          <Button
            type="button"
            variant="secondary"
            onClick={() => void navigate({ to: '/artifacts' })}
          >
            Back to artifacts
          </Button>
        }
      />
    )
  }
  return <Opened api={api} copy={copy.data} userId={userId} />
}

function Opened({
  api,
  copy,
  userId,
}: {
  api: ReturnType<typeof editorApi>
  copy: WorkingCopy
  userId: string
}) {
  const prepared = useMemo(() => prepare(copy.markdown), [copy.markdown])
  const queryClient = useQueryClient()
  const discardUnsaved = prepared.refusal !== null && copy.revision === SEED_REVISION
  useEffect(() => {
    if (!discardUnsaved) return
    api
      .remove(copy.id, SEED_REVISION)
      .then(() => queryClient.invalidateQueries({ queryKey: KEYS.mine }))
      .catch(() => undefined)
  }, [api, copy.id, discardUnsaved, queryClient])
  if (prepared.refusal) return <RefusedView copy={copy} reason={prepared.refusal} />
  return (
    <LiveEditor
      key={`${copy.id}:${copy.artifact_id ?? ''}:${copy.page_id ?? ''}:${copy.parent_working_copy_id ?? ''}:${copy.revision}`}
      api={api}
      copy={copy}
      prepared={prepared}
      userId={userId}
      onReload={async () => {
        await queryClient.refetchQueries({ queryKey: KEYS.copy(copy.id) })
        return queryClient.getQueryState(KEYS.copy(copy.id))?.status === 'success'
      }}
    />
  )
}
