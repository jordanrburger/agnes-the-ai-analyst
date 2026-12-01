import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import {
  ADOPTION_WINDOWS,
  adoptionApi,
  type AdoptionKpis,
  type AdoptionWindow,
} from '../../features/admin-adoption/api'
import { adoptionSections } from '../../features/admin-adoption/sections'
import { DetailPage, LoadFailed, StateView } from '../../patterns'
import { termParams, useUrlSearchTerm } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

type AdoptionSearch = {
  window?: AdoptionWindow
  people_q?: string
  skills_q?: string
  home_q?: string
}

export const Route = createFileRoute('/admin/adoption')({
  validateSearch: (raw: Record<string, unknown>): AdoptionSearch => ({
    ...termParams(raw, ['people_q', 'skills_q', 'home_q']),
    window: ADOPTION_WINDOWS.includes(raw.window as AdoptionWindow)
      ? (raw.window as AdoptionWindow)
      : undefined,
  }),
  component: AdminAdoptionRoute,
})

function AdminAdoptionRoute() {
  const { window = '7d' } = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const { term, setTerm, committed: committedTerm } = useUrlSearchTerm('people_q')
  const { term: skillTerm, setTerm: setSkillTerm } = useUrlSearchTerm('skills_q')
  const home = useUrlSearchTerm('home_q')
  const query = useQuery({
    queryKey: ['admin-adoption', 'kpis', window],
    queryFn: () => adoptionApi(api).kpis(window),
  })

  useEffect(() => {
    document.title = `Adoption — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<AdoptionKpis>
      query={query}
      header={() => ({
        eyebrow: 'Activity center',
        title: 'Adoption',
        subtitle:
          'How the system is really being used: active users, time spent, skills, and sessions. The cards reflect the selected window; trends below always cover the last 30 calendar days (UTC).',
      })}
      sections={(kpis) =>
        adoptionSections(kpis, {
          api,
          window,
          onWindowChange: (value) =>
            navigate({ resetScroll: false, search: (prev) => ({ ...prev, window: value }) }),
          term,
          setTerm,
          committedTerm,
          skillTerm,
          setSkillTerm,
          homeSearch: home,
        })
      }
      wide
      loading="Loading adoption…"
      failed={<LoadFailed what="adoption data" query={query} />}
      notFound={<StateView state="not_found" message="Adoption is not available." />}
    />
  )
}
