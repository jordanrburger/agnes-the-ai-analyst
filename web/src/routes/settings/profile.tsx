import { useQuery } from '@tanstack/react-query'
import { createFileRoute, redirect } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { ApiError } from '../../api/errors'
import { meProfileApi, profileKeys } from '../../features/me-profile/api'
import { accountSections, DisplayNameDialog } from '../../features/me-profile/sections'
import { legacyProfileTarget } from '../../features/settings/legacy'
import { settingsNav, SettingsPending } from '../../features/settings/nav'
import { DetailPage, useLookNext } from '../../patterns'
import { useBrand } from '../../brand'

export const Route = createFileRoute('/settings/profile')({
  beforeLoad: ({ location }) => {
    const target = legacyProfileTarget(location.hash)
    if (target) throw redirect({ href: target, replace: true })
  },
  pendingComponent: SettingsPending,
  component: SettingsProfileRoute,
})

function SettingsProfileRoute() {
  const brand = useBrand()
  const lookNext = useLookNext()
  const { api: client, bootstrap } = Route.useRouteContext()
  const api = meProfileApi(client)
  const query = useQuery({ queryKey: profileKeys.profile, queryFn: api.profile })
  const [editingName, setEditingName] = useState(false)

  useEffect(() => {
    document.title = `Profile — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage
      wide
      nav={settingsNav(bootstrap, 'profile')}
      query={query}
      loading="Loading your profile…"
      failed="Your profile could not be loaded. Reload to try again."
      notFound={query.error instanceof ApiError && query.error.status === 404}
      header={() => ({
        eyebrow: lookNext ? undefined : 'Settings',
        title: 'Profile',
        subtitle: `Who you are in ${brand.full} and how you sign in.`,
      })}
      sections={(profile) => accountSections({ profile, onEditName: () => setEditingName(true) })}
    >
      {query.data && editingName ? (
        <DisplayNameDialog
          open
          profile={query.data}
          api={api}
          onClose={() => setEditingName(false)}
        />
      ) : null}
    </DetailPage>
  )
}
