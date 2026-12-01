import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { detailBackFor } from '../../../bootstrap'
import { humanError } from '../../../api/errorMessages'
import { DetailPage, LoadFailed } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { toast } from '../../../patterns/toast'
import { memoryDomainApi } from '../../../features/memory-domain/api'
import { headerActions } from '../../../features/memory-domain/headerActions'
import { asideSections, mainSections } from '../../../features/memory-domain/sections'
import type { MemoryDomain } from '../../../features/memory-domain/types'
import { itemsCount, LIBRARY_BACK } from '../../../features/memory-domain/words'
import { brandNames } from '../../../brand'
import { useValidatedSearch } from '../../../useValidatedSearch'

const FALLBACK_BACK = { href: '/library?section=memory_domain', label: 'All memory' }

const validateSearch = (raw: Record<string, unknown>): { source?: string } =>
  typeof raw.source === 'string' && raw.source !== '' ? { source: raw.source } : {}

export const Route = createFileRoute('/memory/d/$slug')({
  validateSearch,
  component: MemoryDomainRoute,
})

function MemoryDomainRoute() {
  const { slug } = Route.useParams()
  const { source } = useValidatedSearch(Route)
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => memoryDomainApi(api), [api])
  const queryClient = useQueryClient()
  const brand = brandNames(bootstrap.instance).short
  const queryKey = ['memory-domain', slug]
  const query = useQuery({ queryKey, queryFn: () => client.get(slug, source ?? 'direct') })

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.name ?? slug} — Memory — ${bootstrap.instance.name}`
    }
  }, [query.data, slug, bootstrap.instance.name])

  const refresh = () => queryClient.invalidateQueries({ queryKey })
  const keep = useMutation({
    mutationFn: (domain: MemoryDomain) => client.keepLocal(domain.id),
    onSuccess: () => {
      toast('Kept a local copy', 'success')
      return refresh()
    },
    onError: (error: Error) => toast(`Failed to add: ${humanError(error)}`, 'error'),
  })
  const remove = useMutation({
    mutationFn: (domain: MemoryDomain) => client.removeLocal(domain.id),
    onSuccess: () => {
      toast('Local copy removed', 'success')
      return refresh()
    },
    onError: (error: Error) => toast(`Failed to remove: ${humanError(error)}`, 'error'),
  })

  const back =
    source === 'library'
      ? LIBRARY_BACK
      : (detailBackFor(bootstrap, `/memory/d/${slug}`) ?? FALLBACK_BACK)

  return (
    <DetailPage<MemoryDomain>
      query={query}
      header={(domain) => ({
        eyebrow: 'Memory',
        title: domain.name ?? domain.slug,
        subtitle: (
          <>
            {domain.description}
            <span className="tw:block">{itemsCount(domain.items.length)}</span>
          </>
        ),
        back,
        kind: 'memory',
        ...headerActions(domain, {
          canChat: bootstrap.user.can_chat === true,
          brand,
          pending: keep.isPending || remove.isPending,
          onKeep: () => keep.mutate(domain),
          onRemove: () => remove.mutate(domain),
        }),
      })}
      sections={mainSections}
      aside={asideSections}
      stickyAside
      loading="Loading memory…"
      failed={<LoadFailed what="this memory domain" query={query} />}
      notFound={<StateView state="not_found" message="This memory domain no longer exists." />}
    />
  )
}
