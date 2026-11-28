import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { DetailPage, Note, StateView } from '../patterns'
import { setupApi, type SetupInstall } from '../features/setup/api'
import { setupSections } from '../features/setup/sections'
import { brandNames } from '../brand'

export const Route = createFileRoute('/setup')({
  component: SetupRoute,
})

function SetupRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => setupApi(api), [api])
  const install = useQuery({ queryKey: ['setup', 'install'], queryFn: () => client.install() })
  const brand = brandNames(bootstrap.instance).full

  useEffect(() => {
    document.title = `Setup local agent — ${bootstrap.instance.name || 'AI Harness'}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<SetupInstall>
      query={install}
      header={(setup) => ({
        eyebrow: 'Getting started',
        title: `Install the ${brand} CLI on this machine`,
        subtitle:
          'Connect your terminal and Claude Code to this server. Copy the one-liner below — it downloads and installs the CLI wheel, then seeds your local config.',
        facts: [
          { label: 'Server', value: setup.server_url },
          {
            label: 'Version',
            value: setup.agnes_version ? `v${setup.agnes_version}` : 'Development build',
          },
        ],
      })}
      notes={(setup) =>
        setup.signed_in ? null : (
          <Note tone="neutral" action={{ label: 'Sign in →', href: '/login?next=%2Fsetup' }}>
            You'll need to sign in first to create a personal access token.
          </Note>
        )
      }
      sections={(setup) => setupSections(setup, brand)}
      loading="Loading the setup guide…"
      failed={<StateView state="failed" message="Failed to load the setup guide." />}
      notFound={<StateView state="not_found" message="The setup guide is not available." />}
    />
  )
}
