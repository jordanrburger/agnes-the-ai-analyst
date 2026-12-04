import { createFileRoute } from '@tanstack/react-router'
import { KnowledgeMapBody, type MapPick } from '../../features/knowledge/KnowledgeMapBody'
import { knowledgeNav } from '../../features/knowledge/KnowledgeNav'
import { knowledgeHeader } from '../../features/knowledge/tabs'
import { IndexPage } from '../../patterns'
import { termParams } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

const text = (value: unknown) => (typeof value === 'string' && value ? value : undefined)

function validateSearch(raw: Record<string, unknown>): MapPick & { map_q?: string } {
  const pick = text(raw.pick)
  const doc = pick ? text(raw.doc) : undefined
  const explore = raw.explore === '1' || raw.explore === 1 || pick ? '1' : undefined
  return {
    ...(explore && { explore }),
    ...(pick && { pick }),
    ...(doc && { doc }),
    ...(explore ? termParams(raw, ['map_q']) : {}),
  }
}

export const Route = createFileRoute('/knowledge/map')({
  validateSearch,
  component: KnowledgeMapRoute,
})

function KnowledgeMapRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { explore, pick, doc } = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  return (
    <IndexPage
      header={knowledgeHeader('map')}
      nav={knowledgeNav(api, bootstrap)}
      sections={
        <KnowledgeMapBody
          api={api}
          bootstrap={bootstrap}
          explore={explore === '1'}
          pick={pick}
          doc={doc}
          onPick={(next, how) =>
            void navigate({
              search: (prev) =>
                next.explore && prev.map_q ? { ...next, map_q: prev.map_q } : next,
              replace: how === 'replace',
            })
          }
        />
      }
    />
  )
}
