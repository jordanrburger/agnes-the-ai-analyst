import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { DetailPage } from '../../../../patterns'
import { StateView } from '../../../../patterns/StateView'
import { sessionTranscriptApi, transcriptHint } from '../../../../features/admin-session-detail/api'
import {
  transcriptAside,
  transcriptHeader,
  transcriptNotes,
  transcriptSections,
} from '../../../../features/admin-session-detail/sections'

export const Route = createFileRoute('/admin/sessions/$username/$session_file')({
  component: AdminSessionDetailRoute,
})

function AdminSessionDetailRoute() {
  const { username, session_file } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => sessionTranscriptApi(api), [api])

  const query = useQuery({
    queryKey: ['admin-session-transcript', username, session_file],
    queryFn: () => client.get(username, session_file),
  })

  useEffect(() => {
    document.title = `Session transcript — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const hint = transcriptHint(query.error)

  return (
    <DetailPage
      query={query}
      header={transcriptHeader}
      notes={transcriptNotes}
      sections={transcriptSections}
      aside={transcriptAside}
      loading="Loading transcript…"
      failed={<StateView state="failed" message={hint ?? 'Failed to load this transcript.'} />}
      notFound={<StateView state="not_found" message={hint ?? "This session isn't available."} />}
    />
  )
}
