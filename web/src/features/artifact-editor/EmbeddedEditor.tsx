import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { useEffect, useMemo, useRef } from 'react'
import type { ApiClient } from '../../api/client'
import { StateView } from '../../patterns'
import { editorApi, KEYS } from './api'
import { prepare } from './document'
import type { QuoteSelector } from './highlight'
import { embedsInViewer, type EditorHost } from './host'
import { LiveEditor } from './LiveEditor'

export function EmbeddedEditor({
  client,
  workingCopyId,
  userId,
  caret = null,
  host,
}: {
  client: ApiClient
  workingCopyId: string
  userId: string
  caret?: QuoteSelector | null
  host: Omit<EditorHost, 'embedded'>
}) {
  const api = useMemo(() => editorApi(client), [client])
  const switches = useRouteContext({ from: '__root__' }).bootstrap.switches
  const copy = useQuery({
    queryKey: KEYS.copy(workingCopyId),
    queryFn: () => api.get(workingCopyId),
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
    retry: false,
  })
  const prepared = useMemo(() => (copy.data ? prepare(copy.data.markdown) : null), [copy.data])
  const fallback =
    !!copy.data && (!embedsInViewer(copy.data, switches) || prepared?.refusal != null)
  const hostRef = useRef(host)
  hostRef.current = host
  useEffect(() => {
    if (fallback) hostRef.current.onLeave?.('fallback')
  }, [fallback])

  if (copy.isPending) return <StateView state="loading" message="Opening the editor" />
  if (copy.isError)
    return (
      <StateView
        state="failed"
        message="The editor did not open."
        action={
          <Button type="button" variant="secondary" onClick={() => void copy.refetch()}>
            Try again
          </Button>
        }
      />
    )
  if (fallback || !prepared) return null
  return (
    <LiveEditor
      key={copy.data.id}
      api={api}
      client={client}
      copy={copy.data}
      prepared={prepared}
      userId={userId}
      caret={caret}
      host={{ ...host, embedded: true }}
    />
  )
}
