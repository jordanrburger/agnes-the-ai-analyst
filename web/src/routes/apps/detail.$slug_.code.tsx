import { createFileRoute } from '@tanstack/react-router'
import { ViewerPage } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { stateAction } from '../../patterns/IndexBody'
import { useCodePage } from '../../features/data-app-code/useCodePage'

export const Route = createFileRoute('/apps/detail/$slug_/code')({
  validateSearch: (search: Record<string, unknown>): { file?: string } =>
    typeof search.file === 'string' && search.file ? { file: search.file } : {},
  component: DataAppCodeRoute,
})

function DataAppCodeRoute() {
  const { slug } = Route.useParams()
  const { file } = Route.useSearch()
  const { api } = Route.useRouteContext()
  const { page, overlays } = useCodePage({ api, slug, initialPath: file ?? '' })
  return (
    <ViewerPage
      {...page}
      loading="Loading the code…"
      failed={
        <StateView
          state="failed"
          message="Failed to load this app."
          action={stateAction('failed', undefined, undefined, () => void page.query.refetch?.())}
        />
      }
      notFound={<StateView state="not_found" message="This app no longer exists." />}
    >
      {overlays}
    </ViewerPage>
  )
}
