import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { SlackBindPage } from '../../features/slack-bind/SlackBindPage'
import { slackBindApi } from '../../features/slack-bind/api'

export const Route = createFileRoute('/slack/bind')({
  component: SlackBindRoute,
})

function SlackBindRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch() as Record<string, unknown>
  const client = useMemo(() => slackBindApi(api), [api])
  const code = typeof search.code === 'string' && search.code.trim() ? search.code.trim() : null
  return (
    <SlackBindPage
      key={code ?? ''}
      brand={bootstrap.instance.brand || 'Agnes'}
      email={bootstrap.user.email ?? ''}
      code={code}
      bind={client.bind}
    />
  )
}
