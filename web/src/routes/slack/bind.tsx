import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { SlackBindPage } from '../../features/slack-bind/SlackBindPage'
import { slackBindApi } from '../../features/slack-bind/api'
import { brandNames } from '../../brand'
import { useValidatedSearch } from '../../useValidatedSearch'

type BindSearch = { code?: string }

function validateSearch(raw: Record<string, unknown>): BindSearch {
  const value = typeof raw.code === 'number' ? String(raw.code) : raw.code
  return typeof value === 'string' && value.trim() ? { code: value.trim() } : {}
}

export const Route = createFileRoute('/slack/bind')({
  validateSearch,
  component: SlackBindRoute,
})

function SlackBindRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { code } = useValidatedSearch(Route)
  const client = useMemo(() => slackBindApi(api), [api])
  return (
    <SlackBindPage
      key={code ?? ''}
      brand={brandNames(bootstrap.instance).full}
      email={bootstrap.user.email ?? ''}
      code={code ?? null}
      bind={client.bind}
    />
  )
}
