import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { detailBackFor } from '../../../bootstrap'
import { DetailPage } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { ToastStack, useToasts } from '../../../components/Toaster'
import { packageDetailApi } from '../../../features/catalog-package-detail/api'
import { asideSections, mainSections } from '../../../features/catalog-package-detail/sections'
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
  const client = useMemo(() => packageDetailApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()

  const queryKey = ['catalog-package-detail', slug]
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
        title: pkg.name,
        subtitle: pkg.description || undefined,
        back: backFor(pkg),
        actions: (
          <>
            {pkg.effective_requirement !== 'required' &&
              (pkg.materialized ? (
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={unsubscribe.isPending}
                  onClick={() => unsubscribe.mutate(pkg)}
                >
                  Remove local copy
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={subscribe.isPending}
                  onClick={() => subscribe.mutate(pkg)}
                >
                  Download locally
                </button>
              ))}
            {canChat && (
              <a
                className="detail-ask"
                href={`/chat?q=${encodeURIComponent(`Tell me about the ${pkg.name} data package — what can I analyze with it?`)}`}
              >
                Ask Agnes
              </a>
            )}
          </>
        ),
      })}
      sections={mainSections}
      aside={(pkg) => asideSections(pkg, bootstrap.user.is_admin)}
      loading={<StateView state="loading" message="Loading package…" />}
      failed={<StateView state="failed" message="Failed to load this package." />}
      notFound={<StateView state="not_found" message="This package no longer exists." />}
    >
      <ToastStack toasts={toasts} />
    </DetailPage>
  )
}
