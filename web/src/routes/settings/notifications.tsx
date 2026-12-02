import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { ApiError } from '../../api/errors'
import { meProfileApi, profileKeys } from '../../features/me-profile/api'
import { usePhoneQueries } from '../../features/me-profile/phone'
import { notificationSections } from '../../features/me-profile/sections'
import { settingsNav, SettingsPending } from '../../features/settings/nav'
import { DetailPage, useLookNext } from '../../patterns'
import { useFormSections } from '../../patterns/FormPage'
import { brandNames } from '../../brand'

export const Route = createFileRoute('/settings/notifications')({
  pendingComponent: SettingsPending,
  component: SettingsNotificationsRoute,
})

function SettingsNotificationsRoute() {
  const lookNext = useLookNext()
  const { api: client, bootstrap } = Route.useRouteContext()
  const api = meProfileApi(client)
  const brand = brandNames(bootstrap.instance).short
  const query = useQuery({ queryKey: profileKeys.profile, queryFn: api.profile })
  const phone = usePhoneQueries(api, query.data?.voice_enabled === true)
  const form = useFormSections()

  useEffect(() => {
    document.title = `Notifications — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage
      wide
      nav={settingsNav(bootstrap, 'notifications')}
      query={query}
      loading="Loading your notification settings…"
      failed="Your notification settings could not be loaded. Reload to try again."
      notFound={query.error instanceof ApiError && query.error.status === 404}
      header={() => ({
        eyebrow: lookNext ? undefined : 'Settings',
        title: 'Notifications',
        subtitle: `How ${brand} reaches you, and what is allowed to.`,
      })}
      sections={(profile) =>
        notificationSections({
          profile,
          api,
          brand,
          phone,
          form,
          sources: {
            watches: bootstrap.settings?.watches === true,
            personalAgent: bootstrap.settings?.personal_agent === true,
            personalAgentHref: bootstrap.settings?.personal_agent_href ?? '/me/artifact-updates',
            inbox: bootstrap.settings?.inbox === true,
          },
        })
      }
    >
      {form.guard}
    </DetailPage>
  )
}
