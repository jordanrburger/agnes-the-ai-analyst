import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import {
  ADOPTION_WINDOWS,
  adoptionApi,
  type AdoptionKpis,
  type AdoptionWindow,
} from '../../features/admin-adoption/api'
import { adoptionSections } from '../../features/admin-adoption/sections'
import { DetailPage, StateView } from '../../patterns'

type AdoptionSearch = { window?: AdoptionWindow }

export const Route = createFileRoute('/admin/adoption')({
  validateSearch: (raw: Record<string, unknown>): AdoptionSearch =>
    ADOPTION_WINDOWS.includes(raw.window as AdoptionWindow)
      ? { window: raw.window as AdoptionWindow }
      : { window: undefined },
  component: AdminAdoptionRoute,
})

function AdminAdoptionRoute() {
  const { window = '7d' } = Route.useSearch()
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const [term, setTerm] = useState('')
  const [skillTerm, setSkillTerm] = useState('')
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
          onWindowChange: (value) => navigate({ resetScroll: false, search: { window: value } }),
          term,
          setTerm,
          skillTerm,
          setSkillTerm,
        })
      }
      wide
      loading="Loading adoption…"
      failed={<StateView state="failed" message="Failed to load adoption." />}
      notFound={<StateView state="not_found" message="Adoption is not available." />}
    />
  )
}
