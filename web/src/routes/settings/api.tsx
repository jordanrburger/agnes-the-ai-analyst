import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { ApiError } from '../../api/errors'
import { meProfileApi, profileKeys } from '../../features/me-profile/api'
import { apiSections } from '../../features/me-profile/sections'
import { useTokensQuery } from '../../features/me-profile/tokens'
import { settingsNav, SettingsPending } from '../../features/settings/nav'
import { DetailPage, useLookNext } from '../../patterns'
import { brandNames } from '../../brand'

export const Route = createFileRoute('/settings/api')({
  pendingComponent: SettingsPending,
  component: SettingsApiRoute,
})

function SettingsApiRoute() {
  const lookNext = useLookNext()
  const { api: client, bootstrap } = Route.useRouteContext()
  const api = meProfileApi(client)
  const query = useQuery({ queryKey: profileKeys.profile, queryFn: api.profile })
  const tokens = useTokensQuery(api)
  const [creatingToken, setCreatingToken] = useState(false)

  useEffect(() => {
    document.title = `API & CLI — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage
      wide
      nav={settingsNav(bootstrap, 'api')}
      query={query}
      loading="Loading your tokens…"
      failed="Your tokens could not be loaded. Reload to try again."
      notFound={query.error instanceof ApiError && query.error.status === 404}
      header={() => ({
        eyebrow: lookNext ? undefined : 'Settings',
        title: 'API & CLI',
        subtitle: 'Tokens for the agnes CLI, scripts and editors.',
      })}
      sections={(profile) =>
        apiSections({
          profile,
          api,
          brand: brandNames(bootstrap.instance).short,
          tokens,
          creatingToken,
          onCreateToken: () => setCreatingToken(true),
          onCreateTokenClose: () => setCreatingToken(false),
        })
      }
    />
  )
}
