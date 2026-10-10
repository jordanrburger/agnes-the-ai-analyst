import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { detailBackFor } from '../../../bootstrap'
import { DetailPage } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { ToastStack, useToasts } from '../../../components/Toaster'
import { packageDetailApi } from '../../../features/catalog-package-detail/api'
import { headerActions } from '../../../features/catalog-package-detail/HeaderActions'
import {
  AvailabilityNote,
  availabilityStatus,
  headerFacts,
  mainSections,
  WatchOut,
} from '../../../features/catalog-package-detail/sections'
import type { DataPackageDetail } from '../../../features/catalog-package-detail/types'

type PackageDetailSearch = { from?: string; source?: string }

function validateSearch(raw: Record<string, unknown>): PackageDetailSearch {
  const search: PackageDetailSearch = {}
  if (typeof raw.from === 'string' && raw.from !== '') search.from = raw.from
  if (typeof raw.source === 'string' && raw.source !== '') search.source = raw.source
  return search
}

const FALLBACK_BACK = { href: '/library?section=data_package', label: 'All data packages' }

export const Route = createFileRoute('/catalog/p/$slug')({
  validateSearch,
  component: CatalogPackageDetailRoute,
})

function CatalogPackageDetailRoute() {
  const { slug } = Route.useParams()
  const { from, source } = Route.useSearch()
  const { api, bootstrap } = Route.useRouteContext()
  const canChat = bootstrap.user.can_chat === true
  const brand = bootstrap.instance.brand_short || bootstrap.instance.brand || 'Agnes'
  const client = useMemo(() => packageDetailApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const [tableSearch, setTableSearch] = useState('')

  const queryKey = ['catalog-package-detail', slug, source ?? null]
  const query = useQuery({
    queryKey,
    queryFn: () => client.get(slug, source),
  })
  const sectionBack = detailBackFor(bootstrap, `/catalog/p/${slug}`) ?? FALLBACK_BACK
  const backFor = (pkg: DataPackageDetail) =>
    bootstrap.user.is_admin && from === 'admin'
      ? {
          href: `/admin/data-packages/${encodeURIComponent(pkg.id)}`,
          label: `Back to Admin: ${pkg.name}`,
        }
      : sectionBack

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.name} — Data Packages — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  const invalidate = () => queryClient.invalidateQueries({ queryKey })

  const subscribe = useMutation({
    mutationFn: (pkg: DataPackageDetail) => client.subscribe(pkg.id),
    onSuccess: () => {
      toast('Downloaded locally', 'success')
      return invalidate()
    },
    onError: (e: Error) => toast('Failed to download locally: ' + e.message, 'error'),
  })

  const unsubscribe = useMutation({
    mutationFn: (pkg: DataPackageDetail) => client.unsubscribe(pkg.id),
    onSuccess: () => {
      toast('Local copy removed', 'success')
      return invalidate()
    },
    onError: (e: Error) => toast('Failed to remove local copy: ' + e.message, 'error'),
  })

  return (
    <DetailPage<DataPackageDetail>
      query={query}
      header={(pkg) => ({
        eyebrow: 'Data package',
        title: pkg.name,
        subtitle: pkg.description || undefined,
        back: backFor(pkg),
        kind: 'data',
        facts: headerFacts(pkg),
        status: availabilityStatus(pkg),
        ...headerActions({
          pkg,
          canChat,
          brand,
          isAdmin: bootstrap.user.is_admin,
          pending: pkg.materialized ? unsubscribe.isPending : subscribe.isPending,
          onSubscribe: () => subscribe.mutate(pkg),
          onUnsubscribe: () => unsubscribe.mutate(pkg),
        }),
      })}
      notes={(pkg) => (
        <>
          <AvailabilityNote pkg={pkg} />
          <WatchOut pkg={pkg} />
        </>
      )}
      sections={(pkg) => mainSections(pkg, canChat, { term: tableSearch, setTerm: setTableSearch })}
      wide
      variant="showcase"
      loading={<StateView state="loading" message="Loading package…" />}
      failed={<StateView state="failed" message="Failed to load this package." />}
      notFound={<StateView state="not_found" message="This package no longer exists." />}
    >
      <ToastStack toasts={toasts} />
    </DetailPage>
  )
}
