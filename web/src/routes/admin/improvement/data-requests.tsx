import { createFileRoute } from '@tanstack/react-router'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useDeferredValue, useMemo, useState } from 'react'
import { IndexPage, IndexSection, RowActions, StateView } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import { ApiError } from '../../../api/errors'
import { loadFailureReason } from '../../../api/errorMessages'
import {
  improvementApi,
  type DataRequest,
  type DataRequestResolution,
} from '../../../features/improvement/api'
import {
  dataRequestAside,
  openDataRequestColumns,
  resolvedDataRequestColumns,
} from '../../../features/improvement/data-request-columns'
import { DataRequestResolveDialog } from '../../../features/improvement/DataRequestResolveDialog'
import {
  listSearch,
  openHref,
  termParams,
  useUrlSearchTerm,
  type ListSearch,
} from '../../../patterns/listState'
import { DATA_REQUESTS_PATH, REVIEW_GUIDE_MENU } from '../../../features/improvement/paths'
import { UnclampedSubtitle } from '../../../features/improvement/UnclampedSubtitle'
import { ImprovementTabs, WAITING_TABS_KEY } from '../../../features/improvement/ImprovementTabs'
import { useValidatedSearch } from '../../../useValidatedSearch'
import { useBrand } from '../../../brand'

const subtitle = (brand: string) =>
  `Data that is not in ${brand}, reported by agents when they could not answer without it. One request per missing thing.`

const RESOLVED_WORDS: Record<DataRequestResolution['resolution'], string> = {
  added: 'Marked as added.',
  duplicate: 'Marked as a duplicate.',
  declined: 'Declined.',
}

type DataRequestSearch = { open?: string; resolved_q?: string } & ListSearch

function validateSearch(raw: Record<string, unknown>): DataRequestSearch {
  return {
    ...listSearch(raw),
    ...termParams(raw, ['resolved_q']),
    ...(typeof raw.open === 'string' && raw.open !== '' ? { open: raw.open } : {}),
  }
}

function failureMessage(error: Error): string {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    const message = (error.detail as { message?: unknown }).message
    if (typeof message === 'string') return message
  }
  return error.message
}

export const Route = createFileRoute('/admin/improvement/data-requests')({
  validateSearch,
  component: DataRequestsRoute,
})

function DataRequestsRoute() {
  const brand = useBrand()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const search = useValidatedSearch(Route)
  const queryClient = useQueryClient()

  const { term: openFilter, setTerm: setOpenFilter } = useUrlSearchTerm()
  const { term: closedFilter, setTerm: setClosedFilter } = useUrlSearchTerm('resolved_q')
  const openTerms = useDeferredValue(openFilter.trim())
  const closedTerms = useDeferredValue(closedFilter.trim())
  const open = useQuery({
    queryKey: ['improvement', 'data-requests', 'open', openTerms],
    queryFn: async () => (await client.dataRequests({ state: 'open', q: openTerms })).items,
    placeholderData: keepPreviousData,
  })
  const candidates = useQuery({
    queryKey: ['improvement', 'data-requests', 'open', ''],
    queryFn: async () => (await client.dataRequests({ state: 'open' })).items,
  })
  const closed = useQuery({
    queryKey: ['improvement', 'data-requests', 'closed', closedTerms],
    queryFn: async () => (await client.dataRequests({ state: 'closed', q: closedTerms })).items,
    placeholderData: keepPreviousData,
  })
  const detail = useQuery({
    queryKey: ['improvement', 'data-requests', 'detail', search.open],
    queryFn: () => client.dataRequest(search.open ?? ''),
    enabled: search.open !== undefined,
  })

  const [resolving, setResolving] = useState<DataRequest | null>(null)

  const resolve = useMutation({
    mutationFn: ({ id, body }: { id: string; body: DataRequestResolution }) =>
      client.resolveDataRequest(id, body),
    onSuccess: (_, { body }) => {
      setResolving(null)
      toast(RESOLVED_WORDS[body.resolution], 'success')
      void queryClient.invalidateQueries({ queryKey: ['improvement', 'data-requests'] })
      void queryClient.invalidateQueries({ queryKey: WAITING_TABS_KEY })
    },
    onError: (error: Error) => toast(`Could not resolve it: ${failureMessage(error)}`, 'error'),
  })

  const start = useMutation({
    mutationFn: (id: string) => client.startDataRequest(id),
    onSuccess: () => {
      toast('Marked as in progress. The people who asked see it on their reports.', 'success')
      void queryClient.invalidateQueries({ queryKey: ['improvement', 'data-requests'] })
    },
    onError: (error: Error) =>
      toast(`Could not mark it in progress: ${failureMessage(error)}`, 'error'),
  })

  const anyInProgress = (open.data ?? []).some((row) => row.state === 'in_progress')
  const show = (id: string | undefined) =>
    void navigate({ resetScroll: false, search: (prev) => ({ ...prev, open: id }) })
  const openColumns = useMemo(
    () => openDataRequestColumns((id) => openHref(DATA_REQUESTS_PATH, search, id), anyInProgress),
    [search, anyInProgress],
  )
  const closedColumns = useMemo(
    () => resolvedDataRequestColumns((id) => openHref(DATA_REQUESTS_PATH, search, id)),
    [search],
  )

  const known = [...(open.data ?? []), ...(closed.data ?? [])]
  const opened =
    known.find((row) => row.id === search.open) ??
    (detail.data && detail.data.id === search.open ? detail.data : undefined)

  return (
    <IndexPage
      header={{
        title: 'Improvement',
        subtitle: <UnclampedSubtitle text={subtitle(brand.full)} />,
        menu: REVIEW_GUIDE_MENU,
      }}
      tabs={<ImprovementTabs api={api} bootstrap={bootstrap} path={DATA_REQUESTS_PATH} />}
      sections={
        <>
          <IndexSection
            title="Open requests"
            query={open}
            count={{ noun: 'request' }}
            search={{
              label: 'Search open requests',
              placeholder: 'Search open requests',
              value: openFilter,
              onChange: setOpenFilter,
              server: true,
            }}
            nothingFound="No open request matches the search."
            empty={
              <StateView
                state="empty"
                message={`No data request is waiting. Agents file one when they cannot answer because the data is not in ${brand.full}.`}
              />
            }
            body={{
              columns: openColumns,
              rowKey: (row) => row.id,
              selectedKey: opened?.id,
              onRowActivate: (row) => show(row.id),
              rowActions: {
                quick: (row) => (
                  <RowActions
                    actions={[
                      {
                        label: 'Resolve',
                        disabled: resolve.isPending,
                        onClick: () => setResolving(row),
                      },
                    ]}
                  />
                ),
              },
              messages: {
                loading: 'Loading open data requests',
                empty: '',
                failed: open.error ? 'Failed to load: ' + open.error.message : undefined,
              },
            }}
          />
          <IndexSection
            title="Resolved"
            query={closed}
            count={{ noun: 'request' }}
            search={{
              label: 'Search resolved requests',
              placeholder: 'Search resolved requests',
              value: closedFilter,
              onChange: setClosedFilter,
              server: true,
            }}
            nothingFound="No resolved request matches the search."
            empty={<StateView state="empty" message="No data request has been resolved yet." />}
            body={{
              columns: closedColumns,
              rowKey: (row) => row.id,
              selectedKey: opened?.id,
              onRowActivate: (row) => show(row.id),
              messages: {
                loading: 'Loading resolved data requests',
                empty: '',
                failed: closed.error
                  ? `Couldn't load the resolved data requests. ${loadFailureReason(closed.error)}`
                  : undefined,
              },
            }}
          />
        </>
      }
      aside={dataRequestAside(
        opened,
        detail.isError
          ? 'failed'
          : detail.data && detail.data.id === search.open
            ? detail.data
            : 'loading',
        known,
        {
          resolve: setResolving,
          markInProgress: (row) => start.mutate(row.id),
          close: () => show(undefined),
        },
        detail,
      )}
    >
      <DataRequestResolveDialog
        request={resolving}
        others={candidates.data ?? []}
        busy={resolve.isPending}
        onCancel={() => setResolving(null)}
        onResolve={(body) => resolving && resolve.mutate({ id: resolving.id, body })}
      />
    </IndexPage>
  )
}
