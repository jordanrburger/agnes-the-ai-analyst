import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { SlackBindPage } from '../../features/slack-bind/SlackBindPage'
import { slackBindApi } from '../../features/slack-bind/api'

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
  const { code } = Route.useSearch()
  const client = useMemo(() => slackBindApi(api), [api])
  return (
    <SlackBindPage
      key={code ?? ''}
      brand={bootstrap.instance.brand || 'Agnes'}
      email={bootstrap.user.email ?? ''}
      code={code ?? null}
      bind={client.bind}
    />
  )
}
