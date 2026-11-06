import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { unwrap } from '../../../api/errors'
import {
  domainVerdict,
  realSignIn,
  type SsoTestResult,
  verdict,
} from '../../../features/admin-sso-test/copy'
import { DetailPage, FactList, Note, StateView } from '../../../patterns'

export const Route = createFileRoute('/admin/sso/test-result')({
  component: SsoTestResultRoute,
})

function SsoTestResultRoute() {
  const { api } = Route.useRouteContext()
  const query = useQuery({
    queryKey: ['admin-sso-test-result'],
    queryFn: () => unwrap(api.GET('/api/admin/sso/test-result')),
    retry: false,
  })
  return (
    <DetailPage<SsoTestResult>
      query={query}
      header={() => ({
        title: 'SSO test sign-in result',
        subtitle: 'Side-effect-free: no account was created or linked, no session was issued.',
        back: { href: '/admin/server-config', label: 'Instance settings' },
      })}
      notes={(r) => {
        const v = verdict(r)
        return (
          <Note tone={v.tone} heading={v.tone === 'danger' ? 'Would be refused' : 'Would sign in'}>
            {v.text}
          </Note>
        )
      }}
      sections={(r) => [
        {
          id: 'claims',
          title: 'Resolved claims',
          body: (
            <FactList
              facts={[
                { label: 'Preset', value: `${r.preset_label} (${r.preset})` },
                { label: 'Resolved email', value: r.email || '—' },
                {
                  label: `${r.preset === 'entra' ? 'Directory object ID' : 'User ID'} (${r.subject_claim})`,
                  value: <code>{r.subject || '—'}</code>,
                },
                {
                  label: `${r.preset === 'entra' ? 'Tenant ID' : 'Issuer'} (${r.realm_claim})`,
                  value: <code>{r.realm || '—'}</code>,
                },
                {
                  label: 'Domain allowlist verdict',
                  value: domainVerdict(r),
                  tone: r.domain && !r.domain_allowed ? 'danger' : undefined,
                },
                { label: 'A real sign-in would', value: realSignIn(r) },
              ]}
            />
          ),
        },
      ]}
      loading="Loading the test result"
      failed={
        <StateView
          state="failed"
          size="page"
          titleAs="h1"
          title="The test result could not be loaded"
          message="Reload the page, or run the SSO test sign-in again from Instance settings."
        />
      }
      notFound={
        <StateView
          state="empty"
          size="page"
          titleAs="h1"
          title="No test sign-in yet"
          message="Run the SSO test sign-in from Instance settings; its result opens here."
        />
      }
    />
  )
}
