import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouteContext } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { StateView } from '../../patterns'
import { editorApi, KEYS, type WorkingCopy } from './api'
import { prepare } from './document'
import { embedsInViewer } from './host'
import { LiveEditor } from './LiveEditor'
import { RefusedView } from './RefusedView'

const SEED_REVISION = 1

export function EditorPage({
  client,
  workingCopyId,
  userId,
  stay = false,
}: {
  client: ApiClient
  workingCopyId: string
  userId: string
  stay?: boolean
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
  if (copy.isError) {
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
  return <Opened api={api} client={client} copy={copy.data} userId={userId} stay={stay} />
}

function Opened({
  api,
  client,
  copy,
  userId,
  stay,
}: {
  api: ReturnType<typeof editorApi>
  client: ApiClient
  copy: WorkingCopy
  userId: string
  stay: boolean
}) {
  const prepared = useMemo(() => prepare(copy.markdown), [copy.markdown])
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const switches = useRouteContext({ from: '__root__' }).bootstrap.switches
  const redirect = !stay && prepared.refusal === null && embedsInViewer(copy, switches)
  useEffect(() => {
    if (!redirect || !copy.artifact_id) return
    const params = new URLSearchParams(window.location.search)
    const space = params.get('space')
    const spacePath = params.get('space_path')
    void navigate({
      to: '/artifacts/$artifact_id',
      params: { artifact_id: copy.artifact_id },
      search: {
        edit: true,
        ...(space ? { space, ...(spacePath ? { space_path: spacePath } : {}) } : {}),
      },
      replace: true,
    } as never)
  }, [redirect, copy.artifact_id, navigate])
  const discardUnsaved = prepared.refusal !== null && copy.revision === SEED_REVISION
  useEffect(() => {
    if (!discardUnsaved) return
    api
      .remove(copy.id, SEED_REVISION)
      .then(() => queryClient.invalidateQueries({ queryKey: KEYS.mine }))
      .catch(() => undefined)
  }, [api, copy.id, discardUnsaved, queryClient])
  if (redirect) return <StateView state="loading" message="Opening the editor" />
  if (prepared.refusal) return <RefusedView copy={copy} reason={prepared.refusal} />
  return (
    <LiveEditor
      key={copy.id}
      api={api}
      client={client}
      copy={copy}
      prepared={prepared}
      userId={userId}
    />
  )
}
