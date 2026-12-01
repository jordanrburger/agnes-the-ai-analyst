import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { detailBackFor } from '../../../bootstrap'
import { DetailPage, LoadFailed } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { toast } from '../../../patterns/toast'
import { packageDetailApi } from '../../../features/catalog-package-detail/api'
import { headerActions } from '../../../features/catalog-package-detail/HeaderActions'
import { packageAccessApi } from '../../../features/package-access/api'
import { RequestAccessDialog } from '../../../features/package-access/RequestAccessDialog'
import {
  AvailabilityNote,
  canRequestAccess,
  availabilityStatus,
  headerFacts,
  mainSections,
  WatchOut,
} from '../../../features/catalog-package-detail/sections'
import type { DataPackageDetail } from '../../../features/catalog-package-detail/types'
import { tableLabel } from '../../../features/catalog-package-detail/format'
import { humanError } from '../../../api/errorMessages'
import { termParams, useUrlSearchTerm } from '../../../patterns/listState'
import { brandNames } from '../../../brand'
import { useValidatedSearch } from '../../../useValidatedSearch'

type PackageDetailSearch = { from?: string; source?: string; q?: string }

function validateSearch(raw: Record<string, unknown>): PackageDetailSearch {
  const search: PackageDetailSearch = {}
  if (raw.from === 'admin') search.from = raw.from
  if (raw.source === 'browse' || raw.source === 'my-stack' || raw.source === 'library')
    search.source = raw.source
  return { ...search, ...termParams(raw, ['q']) }
}

const FALLBACK_BACK = { href: '/library?section=data_package', label: 'All data packages' }

export const Route = createFileRoute('/catalog/p/$slug')({
  validateSearch,
  component: CatalogPackageDetailRoute,
})

function CatalogPackageDetailRoute() {
  const { slug } = Route.useParams()
  const search = useValidatedSearch(Route)
  const { from, source } = search
  const { api, bootstrap } = Route.useRouteContext()
  const canChat = bootstrap.user.can_chat === true
  const brand = brandNames(bootstrap.instance).short
  const client = useMemo(() => packageDetailApi(api), [api])
  const queryClient = useQueryClient()
  const accessClient = useMemo(() => packageAccessApi(api), [api])
  const { term: tableSearch, setTerm: setTableSearch } = useUrlSearchTerm('q', { search })
  const [requesting, setRequesting] = useState<string[] | null>(null)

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
          label: `${pkg.name} in Admin`,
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
    onError: (e: Error) => toast('Failed to download locally: ' + humanError(e), 'error'),
  })

  const unsubscribe = useMutation({
    mutationFn: (pkg: DataPackageDetail) => client.unsubscribe(pkg.id),
    onSuccess: () => {
      toast('Local copy removed', 'success')
      return invalidate()
    },
    onError: (e: Error) => toast('Failed to remove local copy: ' + humanError(e), 'error'),
  })

  const requestable = (query.data?.tables ?? []).filter(canRequestAccess)
  const destination = query.data?.request_access?.destination
  const openRequest = (tableId?: string) =>
    setRequesting(tableId ? [tableId] : requestable.map((t) => t.id))
  const dialog =
    requesting && query.data && destination ? (
      <RequestAccessDialog
        slug={slug}
        packageName={query.data.name}
        destination={destination}
        tables={requestable.map((t) => ({
          id: t.id,
          name: tableLabel(t),
          state: t.access?.state ?? 'no_access',
        }))}
        preselected={requesting}
        client={accessClient}
        onRequested={() => void invalidate()}
        onClose={() => setRequesting(null)}
      />
    ) : null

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
          {dialog}
        </>
      )}
      sections={(pkg) =>
        mainSections(
          pkg,
          canChat,
          { term: tableSearch, setTerm: setTableSearch },
          pkg.request_access ? openRequest : undefined,
        )
      }
      wide
      variant="showcase"
      loading="Loading package…"
      failed={<LoadFailed what="this package" query={query} />}
      notFound={<StateView state="not_found" message="This package no longer exists." />}
    ></DetailPage>
  )
}
