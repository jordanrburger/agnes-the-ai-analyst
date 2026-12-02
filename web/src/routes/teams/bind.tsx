import { useQuery } from '@tanstack/react-query'
import { createFileRoute, useLocation } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { teamsBindApi, type TeamsLink } from '../../features/teams-bind/api'
import { LinkCheckFailed } from '../../features/teams-bind/LinkCheckFailed'
import { Note } from '../../patterns'
import { FormPage, type FormSection } from '../../patterns/FormPage'
import { brandNames } from '../../brand'

function codeFromHash(hash: string): string | null {
  const code = new URLSearchParams(hash.replace(/^#/, '')).get('code')?.trim()
  return code ? code : null
}

export const Route = createFileRoute('/teams/bind')({
  component: TeamsBindRoute,
})

function TeamsBindRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const code = codeFromHash(useLocation({ select: (location) => location.hash }))
  const client = useMemo(() => teamsBindApi(api), [api])
  const brand = brandNames(bootstrap.instance).full
  const email = bootstrap.user.email ?? ''
  const [outcome, setOutcome] = useState<'ok' | 'invalid' | null>(null)
  const query = useQuery({
    queryKey: ['teams-bind', code ?? ''],
    queryFn: () => client.preview(code),
    retry: false,
  })

  const linkSection = (link: Extract<TeamsLink, { state: 'ready' }>): FormSection => ({
    id: 'link',
    title: 'Accounts to link',
    fields: [
      {
        kind: 'readonly',
        name: 'teams',
        label: 'Microsoft Teams account',
        value: link.displayName,
      },
      { kind: 'readonly', name: 'agnes', label: `${brand} account`, value: email },
    ],
    values: {},
    submitLabel: 'Link my Teams account',
    onSubmit: async () => {
      setOutcome(await client.bind(link.code))
    },
  })

  return (
    <FormPage<TeamsLink>
      query={query}
      header={(link) => ({
        title: 'Link your Microsoft Teams account',
        subtitle:
          link.state === 'ready' && outcome === null
            ? `Continue only if you asked for this link in a Teams chat with ${brand} and the Teams account below is yours.`
            : undefined,
      })}
      notes={(link) => notice(link, outcome, brand, email)}
      sections={(link) => (link.state === 'ready' && outcome === null ? [linkSection(link)] : [])}
      loading="Loading the Teams link"
      failed={<LinkCheckFailed onRetry={() => void query.refetch()} />}
      width="narrow"
    />
  )
}

function notice(link: TeamsLink, outcome: 'ok' | 'invalid' | null, brand: string, email: string) {
  if (outcome === 'ok')
    return (
      <Note
        tone="neutral"
        heading="Teams account linked"
        actions={[{ label: `Open ${brand}`, href: '/' }]}
      >
        Your Teams account is now linked to {email}. Go back to Teams and message {brand} again.
      </Note>
    )
  if (outcome === 'invalid' || link.state === 'invalid')
    return (
      <Note tone="warn" heading="This link can't be used">
        It has expired or was already used. Message {brand} in Teams again to get a new link.
      </Note>
    )
  if (link.state === 'unnamed')
    return (
      <Note tone="warn" heading="This link doesn't name a Teams account">
        It can't be confirmed without knowing which Teams account it links. Message {brand} in Teams
        again to get a new link.
      </Note>
    )
  if (link.state === 'missing')
    return (
      <Note tone="neutral" heading="Nothing to link">
        Open this page from the link {brand} sends you in a Teams chat. If you had to sign in first,
        the link was lost on the way: message {brand} in Teams again for a new one.
      </Note>
    )
  if (link.state === 'off')
    return (
      <Note tone="neutral" heading="Teams is not set up here">
        Linking a Teams account is not available on this instance. Ask an admin.
      </Note>
    )
  return null
}
