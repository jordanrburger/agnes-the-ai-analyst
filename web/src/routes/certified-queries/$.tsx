import { createFileRoute, useRouterState } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useAppToast } from '../../components/Toaster'
import { DetailPage, StateView, type DetailSection } from '../../patterns'
import { certifiedQueriesApi } from '../../features/certified-queries/api'
import { CertificationSection } from '../../features/certified-queries/CertificationSection'
import { StateBadge } from '../../features/certified-queries/columns'
import { DefinitionSection } from '../../features/certified-queries/DefinitionSection'
import type { CertifiedQueryDetail } from '../../features/certified-queries/types'
import {
  CERTIFIED_QUERIES_PATH,
  certifiedQueryRefFromHref,
} from '../../features/certified-queries/url'
import { LeaveGuard } from '../../features/metrics/LeaveGuard'

export const Route = createFileRoute('/certified-queries/$')({
  component: CertifiedQueryDetailRoute,
})

function CertifiedQueryDetailRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => certifiedQueriesApi(api), [api])
  const toast = useAppToast()
  const href = useRouterState({ select: (state) => state.location.href })
  const ref = certifiedQueryRefFromHref(href)
  const [dirty, setDirty] = useState(false)

  const query = useQuery({
    queryKey: ['certified-queries', 'detail', ref],
    queryFn: () => client.detail(ref),
  })

  const sections = (row: CertifiedQueryDetail): DetailSection[] => [
    { id: 'definition', title: 'Definition', body: <DefinitionSection row={row} /> },
    {
      id: 'certification',
      title: 'Certification',
      badges: <StateBadge state={row.certification.state} />,
      body: (
        <CertificationSection
          api={api}
          client={client}
          row={row}
          isAdmin={bootstrap.user.is_admin}
          onDirtyChange={setDirty}
          toast={toast}
        />
      ),
    },
  ]

  return (
    <DetailPage<CertifiedQueryDetail>
      query={query}
      header={(row) => ({
        eyebrow: 'Certified query',
        title: row.title,
        subtitle: row.slug,
        back: { href: CERTIFIED_QUERIES_PATH, label: 'Certified queries' },
      })}
      sections={sections}
      loading={<StateView state="loading" message="Loading…" />}
      failed={<StateView state="failed" message="Failed to load this certified query." />}
      notFound={
        <StateView
          state="not_found"
          message="This certified query does not exist or you cannot read it."
        />
      }
    >
      <LeaveGuard dirty={dirty} />
    </DetailPage>
  )
}
