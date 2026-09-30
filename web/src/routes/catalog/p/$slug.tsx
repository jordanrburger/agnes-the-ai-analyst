import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { DetailPage } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { ToastStack, useToasts } from '../../../components/Toaster'
import { packageDetailApi } from '../../../features/catalog-package-detail/api'
import { asideSections, mainSections } from '../../../features/catalog-package-detail/sections'
import type { DataPackageDetail } from '../../../features/catalog-package-detail/types'

export const Route = createFileRoute('/catalog/p/$slug')({
  component: CatalogPackageDetailRoute,
})

function CatalogPackageDetailRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => packageDetailApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()

  const queryKey = ['catalog-package-detail', slug]
  const query = useQuery({
    queryKey,
    queryFn: () => client.get(slug),
  })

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
        back: { href: '/library?section=data_package', label: 'All data packages' },
        actions: (
          <>
            {pkg.effective_requirement !== 'required' &&
              (pkg.in_stack ? (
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
            <a
              className="detail-ask"
              href={`/chat?q=${encodeURIComponent(`Tell me about the ${pkg.name} data package — what can I analyze with it?`)}`}
            >
              Ask Agnes
            </a>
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
