import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import {
  cliAuthApi,
  parseLoopbackRequest,
  type LoopbackRequest,
} from '../../../features/cli-auth/api'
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
  const parsed = parseLoopbackRequest(search)
  const query =
    parsed.kind === 'ready'
      ? { data: parsed.request, isPending: false, isError: false }
      : { isPending: false, isError: true }

  const instanceName = bootstrap.instance.name
  const copy = {
    cli: {
      eyebrow: 'CLI',
      title: `Authorize the ${brand} CLI`,
      subtitle: `A command-line login on this computer is requesting access to ${instanceName}.`,
      sectionTitle: 'Command-line sign-in',
      description: (
        <>
          Approving creates a personal access token (valid 90 days) and hands it back to the
          terminal automatically. Only continue if you just ran <code>agnes auth login</code> on
          this machine or pressed Sign in in the Agnes app.
        </>
      ),
      note: (
        <>
          Didn&rsquo;t just run <code>agnes auth login</code> or press Sign in in the Agnes app?
          Cancel and nothing is created.
        </>
      ),
    },
    ios: {
      eyebrow: 'iPhone',
      title: `Authorize the ${brand} iPhone app`,
      subtitle: `The ${brand} iPhone app is requesting access to ${instanceName}.`,
      sectionTitle: 'iPhone app sign-in',
      description: (
        <>
          Approving creates a personal access token (valid 90 days) and hands it back to the {brand}{' '}
          iPhone app automatically. Only continue if you just pressed Sign in in the {brand} iPhone
          app.
        </>
      ),
      note: (
        <>
          Didn&rsquo;t just press Sign in in the {brand} iPhone app? Cancel and nothing is created.
        </>
      ),
    },
  }
  const clientCopy =
    parsed.kind === 'ready' && parsed.request.redirect === 'ios' ? copy.ios : copy.cli

  const authorize = (loopback: LoopbackRequest): FormSection => ({
    id: 'authorize',
    title: clientCopy.sectionTitle,
    description: clientCopy.description,
    fields: [
      { kind: 'readonly', name: 'instance', label: 'Instance', value: instanceName },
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
        eyebrow: clientCopy.eyebrow,
        title: clientCopy.title,
        subtitle: clientCopy.subtitle,
      })}
      notes={() => (
        <Note tone="neutral" action={{ label: 'Cancel', href: '/' }}>
          {clientCopy.note}
        </Note>
      )}
      sections={(loopback) => [authorize(loopback)]}
      loading="Loading…"
      failed={
        parsed.kind === 'outdated-client' ? (
          <StateView
            state="blocked"
            size="page"
            titleAs="h1"
            title={clientCopy.title}
            message={
              <>
                This sign-in came from an older Agnes CLI. Cancel it in the terminal (Ctrl-C), run{' '}
                <code>agnes self-upgrade</code>, then <code>agnes auth login</code> again. If it
                came from the Agnes app, update the app.
              </>
            }
          />
        ) : (
          <StateView
            state="failed"
            size="page"
            titleAs="h1"
            title={clientCopy.title}
            message="This sign-in link is invalid. Run agnes auth login again from your terminal, or press Sign in again in the app."
          />
        )
      }
    />
  )
}
