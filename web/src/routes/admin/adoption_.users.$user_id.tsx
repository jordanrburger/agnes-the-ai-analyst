import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { ADOPTION_WINDOWS, type AdoptionWindow } from '../../features/admin-adoption/api'
import { adoptionUserApi, type AdoptionUserDetail } from '../../features/admin-adoption-user/api'
import {
  adoptionUserNotes,
  adoptionUserSections,
} from '../../features/admin-adoption-user/sections'
import { DetailPage, StateView } from '../../patterns'

type AdoptionUserSearch = { window?: AdoptionWindow }

export const Route = createFileRoute('/admin/adoption_/users/$user_id')({
  validateSearch: (raw: Record<string, unknown>): AdoptionUserSearch =>
    ADOPTION_WINDOWS.includes(raw.window as AdoptionWindow)
      ? { window: raw.window as AdoptionWindow }
      : { window: undefined },
  component: AdminAdoptionUserRoute,
})

function displayName({ user }: AdoptionUserDetail): string {
  return user.name || user.email || 'User'
}

function AdminAdoptionUserRoute() {
  const { user_id } = Route.useParams()
  const { window = '7d' } = Route.useSearch()
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const [skillTerm, setSkillTerm] = useState('')
  const [toolTerm, setToolTerm] = useState('')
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
          onWindowChange: (value) => navigate({ search: { window: value } }),
          skillTerm,
          setSkillTerm,
          toolTerm,
          setToolTerm,
        })
      }
      wide
      loading="Loading adoption…"
      failed={<StateView state="failed" message="Failed to load adoption." />}
      notFound={<StateView state="not_found" message="User not found." />}
    />
  )
}
