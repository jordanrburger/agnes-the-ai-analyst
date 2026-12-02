import { createFileRoute } from '@tanstack/react-router'
import { ViewerPage } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { stateAction } from '../../patterns/IndexBody'
import { useCodePage } from '../../features/data-app-code/useCodePage'
import { useValidatedSearch } from '../../useValidatedSearch'

export const Route = createFileRoute('/apps/detail/$slug_/code')({
  validateSearch: (search: Record<string, unknown>): { file?: string; view?: string } => ({
    ...(typeof search.file === 'string' && search.file ? { file: search.file } : {}),
    ...(typeof search.view === 'string' && search.view ? { view: search.view.slice(0, 128) } : {}),
  }),
  remountDeps: ({ params }) => params.slug,
  component: DataAppCodeRoute,
})

function DataAppCodeRoute() {
  const { slug } = Route.useParams()
  const { file, view } = useValidatedSearch(Route)
  const { api } = Route.useRouteContext()
  const { page, overlays } = useCodePage({
    api,
    slug,
    initialPath: file ?? '',
    initialView: view,
  })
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
