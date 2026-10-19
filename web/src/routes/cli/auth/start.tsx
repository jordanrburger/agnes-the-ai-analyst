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

  const native = parsed.kind === 'ready' && parsed.request.redirect === 'ios'

  const authorize = (loopback: LoopbackRequest): FormSection => ({
    id: 'authorize',
    title: native ? 'iPhone app sign-in' : 'Command-line sign-in',
    description: native ? (
      <>
        Approving creates a personal access token (valid 90 days) and hands it back to the Agnes
        iPhone app automatically. Only continue if you just pressed Sign in in the Agnes iPhone app.
      </>
    ) : (
      <>
        Approving creates a personal access token (valid 90 days) and hands it back to the terminal
        automatically. Only continue if you just ran <code>agnes auth login</code> on this machine
        or pressed Sign in in the Agnes app.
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
        eyebrow: native ? 'iPhone' : 'CLI',
        title: native ? `Authorize the ${brand} iPhone app` : `Authorize the ${brand} CLI`,
        subtitle: native
          ? `The Agnes iPhone app is requesting access to ${bootstrap.instance.name}.`
          : `A command-line login on this computer is requesting access to ${bootstrap.instance.name}.`,
      })}
      notes={() => (
        <Note tone="neutral" action={{ label: 'Cancel', href: '/' }}>
          {native ? (
            <>
              Didn&rsquo;t just press Sign in in the Agnes iPhone app? Cancel and nothing is
              created.
            </>
          ) : (
            <>
              Didn&rsquo;t just run <code>agnes auth login</code> or press Sign in in the Agnes app?
              Cancel and nothing is created.
            </>
          )}
        </Note>
      )}
      sections={(loopback) => [authorize(loopback)]}
      loading="Loading…"
      failed={
        parsed.kind === 'outdated-client' ? (
          <StateView
            state="blocked"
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
            message="This sign-in link is invalid. Run agnes auth login again from your terminal, or press Sign in again in the app."
          />
        )
      }
    />
  )
}
