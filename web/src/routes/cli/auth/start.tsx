import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { cliAuthApi, loopbackRequest, type LoopbackRequest } from '../../../features/cli-auth/api'
import { Note, StateView } from '../../../patterns'
import { FormPage, type FormSection } from '../../../patterns/FormPage'

export const Route = createFileRoute('/cli/auth/start')({
  component: CliAuthStartRoute,
})

function CliAuthStartRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const client = useMemo(() => cliAuthApi(api), [api])
  const brand = bootstrap.instance.brand || 'Agnes'
  const request = loopbackRequest(search)
  const query = request
    ? { data: request, isPending: false, isError: false }
    : { isPending: false, isError: true }

  const authorize = (loopback: LoopbackRequest): FormSection => ({
    id: 'authorize',
    title: 'Command-line sign-in',
    description: (
      <>
        Approving creates a personal access token (valid 90 days) and hands it back to the terminal
        automatically. Only continue if you just ran <code>agnes auth login</code> on this machine.
      </>
    ),
    fields: [
      { kind: 'readonly', name: 'instance', label: 'Instance', value: bootstrap.instance.name },
      {
        kind: 'readonly',
        name: 'account',
        label: 'Signed in as',
        value: bootstrap.user.email ?? '',
      },
    ],
    values: {},
    submitLabel: 'Authorize',
    onSubmit: async () => {
      const { redirect_url } = await client.authorize(loopback)
      window.location.assign(redirect_url)
    },
  })

  return (
    <FormPage<LoopbackRequest>
      query={query}
      header={() => ({
        eyebrow: 'CLI',
        title: `Authorize the ${brand} CLI`,
        subtitle: `A command-line login on this computer is requesting access to ${bootstrap.instance.name}.`,
      })}
      notes={() => (
        <Note tone="neutral" action={{ label: 'Cancel', href: '/', variant: 'secondary' }}>
          Didn&rsquo;t just run <code>agnes auth login</code>? Cancel and nothing is created.
        </Note>
      )}
      sections={(loopback) => [authorize(loopback)]}
      loading={<StateView state="loading" message="Loading…" />}
      failed={
        <StateView
          state="failed"
          message="This sign-in link is invalid. Run agnes auth login again from your terminal."
        />
      }
    />
  )
}
