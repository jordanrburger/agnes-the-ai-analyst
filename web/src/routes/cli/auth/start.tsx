import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import {
  cliAuthApi,
  parseLoopbackRequest,
  validateLoopbackSearch,
  type LoopbackRequest,
} from '../../../features/cli-auth/api'
import { Note, pluralize, StateView } from '../../../patterns'
import { FormPage, type FormSection } from '../../../patterns/FormPage'
import { brandNames } from '../../../brand'
import { useValidatedSearch } from '../../../useValidatedSearch'

export const Route = createFileRoute('/cli/auth/start')({
  validateSearch: validateLoopbackSearch,
  component: CliAuthStartRoute,
})

function CliAuthStartRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const client = useMemo(() => cliAuthApi(api), [api])
  const brand = brandNames(bootstrap.instance).full
  const parsed = parseLoopbackRequest(search)
  const elevateMinutes = parsed.kind === 'ready' ? parsed.request.elevate_minutes : undefined
  const asksElevation = search.elevate !== undefined
  const elevationBlocked = elevateMinutes !== undefined && !bootstrap.user.is_admin
  const query =
    parsed.kind === 'ready' && !elevationBlocked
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
          this machine or pressed Sign in in the {brand} app.
        </>
      ),
      note: (
        <>
          Didn&rsquo;t just run <code>agnes auth login</code> or press Sign in in the {brand} app?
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
  const duration = elevateMinutes === undefined ? '' : pluralize(elevateMinutes, 'minute')
  const elevateCopy = {
    eyebrow: 'CLI',
    title: `Allow full admin access for the ${brand} CLI`,
    subtitle: `The ${brand} CLI on this computer is asking to use your full admin access to ${instanceName} for ${duration}.`,
    sectionTitle: 'Admin elevation',
    description: (
      <>
        Approving lets the command line on this computer read and change everything you can as an
        admin, including other people&rsquo;s private work, for {duration}. Then it goes back to
        your normal sign-in. Only continue if you just ran <code>agnes auth elevate</code> and know
        what it is for. If an agent asked you to approve this, check what it is about to do first.
      </>
    ),
    note: (
      <>
        Didn&rsquo;t just run <code>agnes auth elevate</code>? Cancel and nothing changes.
      </>
    ),
  }
  const clientCopy = asksElevation
    ? elevateCopy
    : parsed.kind === 'ready' && parsed.request.redirect === 'ios'
      ? copy.ios
      : copy.cli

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
      ...(loopback.elevate_minutes !== undefined
        ? [
            {
              kind: 'readonly' as const,
              name: 'duration',
              label: 'For',
              value: duration,
            },
          ]
        : []),
    ],
    values: {},
    submitLabel: loopback.elevate_minutes !== undefined ? `Allow for ${duration}` : 'Authorize',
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
        elevationBlocked ? (
          <StateView
            state="blocked"
            size="page"
            titleAs="h1"
            title={clientCopy.title}
            message={
              <>
                Only an admin can allow full admin access. Cancel the command in your terminal
                (Ctrl-C) and ask an admin to do this task.
              </>
            }
          />
        ) : parsed.kind === 'outdated-client' ? (
          <StateView
            state="blocked"
            size="page"
            titleAs="h1"
            title={clientCopy.title}
            message={
              <>
                This sign-in came from an older Agnes CLI. Cancel it in the terminal (Ctrl-C), run{' '}
                <code>agnes self-upgrade</code>, then <code>agnes auth login</code> again. If it
                came from the {brand} app, update the app.
              </>
            }
          />
        ) : (
          <StateView
            state="not_found"
            size="page"
            titleAs="h1"
            title={clientCopy.title}
            message={
              asksElevation ? (
                <>
                  This approval link is invalid. Run <code>agnes auth elevate</code> again from your
                  terminal.
                </>
              ) : (
                'This sign-in link is invalid. Run agnes auth login again from your terminal, or press Sign in again in the app.'
              )
            }
          />
        )
      }
    />
  )
}
