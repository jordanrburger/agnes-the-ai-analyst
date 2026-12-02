import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { ADOPTION_WINDOWS, type AdoptionWindow } from '../../features/admin-adoption/api'
import { adoptionUserApi, type AdoptionUserDetail } from '../../features/admin-adoption-user/api'
import {
  adoptionUserNotes,
  adoptionUserSections,
} from '../../features/admin-adoption-user/sections'
import { DetailPage, LoadFailed, StateView } from '../../patterns'
import { termParams, useUrlSearchTerm } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

type AdoptionUserSearch = { window?: AdoptionWindow; skills_q?: string; tools_q?: string }

export const Route = createFileRoute('/admin/adoption_/users/$user_id')({
  validateSearch: (raw: Record<string, unknown>): AdoptionUserSearch => ({
    ...termParams(raw, ['skills_q', 'tools_q']),
    window: ADOPTION_WINDOWS.includes(raw.window as AdoptionWindow)
      ? (raw.window as AdoptionWindow)
      : undefined,
  }),
  component: AdminAdoptionUserRoute,
})

function displayName({ user }: AdoptionUserDetail): string {
  return user.name || user.email || 'User'
}

function AdminAdoptionUserRoute() {
  const { user_id } = Route.useParams()
  const { window = '7d' } = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const { term: skillTerm, setTerm: setSkillTerm } = useUrlSearchTerm('skills_q')
  const { term: toolTerm, setTerm: setToolTerm } = useUrlSearchTerm('tools_q')
  const query = useQuery({
    queryKey: ['admin-adoption-user', user_id, 'detail', window],
    queryFn: () => adoptionUserApi(api, user_id).detail(window),
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === user_id ? previous : undefined,
  })

  const name = query.data ? displayName(query.data) : null
  useEffect(() => {
    document.title = name
      ? `Adoption · ${name} — ${bootstrap.instance.name}`
      : `Adoption — ${bootstrap.instance.name}`
  }, [name, bootstrap.instance.name])

  return (
    <DetailPage<AdoptionUserDetail>
      query={query}
      header={(detail) => ({
        eyebrow: 'Adoption · user',
        title: displayName(detail),
        subtitle:
          detail.user.name && detail.user.email
            ? detail.user.email
            : 'Per-user adoption — time spent, sessions, skills, and tools.',
        back: { href: '/admin/adoption', label: 'Adoption' },
        media: {
          name: detail.user.name || detail.user.email,
          seed: detail.user.email || detail.user.id,
          shape: 'avatar',
        },
      })}
      notes={adoptionUserNotes}
      sections={(detail) =>
        adoptionUserSections(detail, {
          api,
          userId: user_id,
          window,
          onWindowChange: (value) => navigate({ search: (prev) => ({ ...prev, window: value }) }),
          skillTerm,
          setSkillTerm,
          toolTerm,
          setToolTerm,
        })
      }
      wide
      loading="Loading adoption…"
      failed={<LoadFailed what="adoption data" query={query} />}
      notFound={<StateView state="not_found" message="User not found." />}
    />
  )
}
