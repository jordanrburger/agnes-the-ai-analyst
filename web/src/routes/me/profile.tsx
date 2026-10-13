import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { ApiError } from '../../api/errors'
import { meProfileApi, profileKeys } from '../../features/me-profile/api'
import { usePhoneQueries } from '../../features/me-profile/phone'
import {
  DisplayNameDialog,
  profileAside,
  profileHeader,
  profileSections,
} from '../../features/me-profile/sections'
import { useTokensQuery } from '../../features/me-profile/tokens'
import { DetailPage } from '../../patterns'
import { useFormSections } from '../../patterns/FormPage'

export const Route = createFileRoute('/me/profile')({
  component: MeProfileRoute,
})

function MeProfileRoute() {
  const { api: client, bootstrap } = Route.useRouteContext()
  const api = meProfileApi(client)
  const brand = bootstrap.instance.brand_short || bootstrap.instance.brand
  const query = useQuery({ queryKey: profileKeys.profile, queryFn: api.profile })
  const access = useQuery({ queryKey: profileKeys.access, queryFn: api.effectiveAccess })
  const tokens = useTokensQuery(api)
  const phone = usePhoneQueries(api, query.data?.voice_enabled === true)
  const form = useFormSections()
  const [creatingToken, setCreatingToken] = useState(false)
  const [editingName, setEditingName] = useState(false)

  useEffect(() => {
    document.title = `Profile — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage
      query={query}
      loading="Loading your profile…"
      failed="Your profile could not be loaded. Reload to try again."
      notFound={query.error instanceof ApiError && query.error.status === 404}
      header={(profile) => profileHeader(profile, () => setEditingName(true))}
      sections={(profile) =>
        profileSections({
          profile,
          api,
          brand,
          access,
          tokens,
          phone,
          form,
          creatingToken,
          onCreateToken: () => setCreatingToken(true),
          onCreateTokenClose: () => setCreatingToken(false),
        })
      }
      aside={(profile) => profileAside(profile, access)}
    >
      {query.data && editingName ? (
        <DisplayNameDialog
          open
          profile={query.data}
          api={api}
          onClose={() => setEditingName(false)}
        />
      ) : null}
      {form.guard}
    </DetailPage>
  )
}
