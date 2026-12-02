import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { ApiError } from '../../api/errors'
import { meProfileApi, profileKeys } from '../../features/me-profile/api'
import { myConnectionsApi } from '../../features/my-connections/api'
import { accessSections } from '../../features/me-profile/sections'
import { settingsNav, SettingsPending } from '../../features/settings/nav'
import { DetailPage, useLookNext } from '../../patterns'
import { useFormSections } from '../../patterns/FormPage'
import { brandNames } from '../../brand'

export const Route = createFileRoute('/settings/access')({
  pendingComponent: SettingsPending,
  component: SettingsAccessRoute,
})

function SettingsAccessRoute() {
  const lookNext = useLookNext()
  const { api: client, bootstrap } = Route.useRouteContext()
  const api = meProfileApi(client)
  const brand = brandNames(bootstrap.instance).short
  const query = useQuery({ queryKey: profileKeys.profile, queryFn: api.profile })
  const access = useQuery({ queryKey: profileKeys.access, queryFn: api.effectiveAccess })
  const mine = useQuery({
    queryKey: ['my-connections', {}],
    queryFn: () => myConnectionsApi(client).list({}),
  })
  const connections = useMemo(
    () => (mine.isError ? null : new Set((mine.data?.sources ?? []).map((source) => source.id))),
    [mine.data, mine.isError],
  )
  const form = useFormSections()

  useEffect(() => {
    document.title = `Access — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage
      wide
      nav={settingsNav(bootstrap, 'access')}
      query={query}
      loading="Loading your access…"
      failed="Your access could not be loaded. Reload to try again."
      notFound={query.error instanceof ApiError && query.error.status === 404}
      header={() => ({
        eyebrow: lookNext ? undefined : 'Settings',
        title: 'Access',
        subtitle: `What you can reach in ${brand}, and why.`,
      })}
      sections={(profile) => accessSections({ profile, api, brand, access, connections, form })}
    >
      {form.guard}
    </DetailPage>
  )
}
