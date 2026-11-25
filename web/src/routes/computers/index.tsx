import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useState } from 'react'
import { ListPanePage, PrimaryActionButton, StateView } from '../../patterns'
import { SPLIT_WITH_NAV_QUERY, useNarrow } from '../../patterns/useNarrow'
import { COMPUTERS_KEY, computerKey, computersApi } from '../../features/computers/api'
import { ComputerDetail } from '../../features/computers/ComputerDetail'
import { ComputersList } from '../../features/computers/ComputersList'
import { byDefaultThenName } from '../../features/computers/model'
import { NewComputerDialog } from '../../features/computers/NewComputerDialog'
import { computerSiteLinkOn } from '../../features/computers/siteLink'
import { settingsNav } from '../../features/settings/nav'

type ComputersSearch = { computer?: string; q?: string; from?: string; add_site?: string }

function validateSearch(raw: Record<string, unknown>): ComputersSearch {
  const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
  const from = text(raw.from)
  return {
    computer: text(raw.computer),
    q: text(raw.q),
    from: from?.startsWith('/') && !from.startsWith('//') ? from : undefined,
    add_site: text(raw.add_site),
  }
}

export const Route = createFileRoute('/computers/')({
  validateSearch,
  component: ComputersRoute,
})

const HREF = '/computers'

function ComputersRoute() {
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const { bootstrap } = Route.useRouteContext()
  const client = useQueryClient()
  const narrow = useNarrow(SPLIT_WITH_NAV_QUERY)
  const [creating, setCreating] = useState(false)
  const list = useQuery({ queryKey: COMPUTERS_KEY, queryFn: computersApi.list })
  const computers = list.data ? [...list.data].sort(byDefaultThenName) : undefined
  const selected =
    computers?.find((computer) => computer.id === search.computer) ??
    (!narrow && !search.computer ? computers?.[0] : undefined)
  const open = (id: string | undefined, push = true) =>
    void navigate({
      search: (prev) => ({ ...prev, computer: id }),
      replace: !push,
      resetScroll: false,
    })
  const create = useMutation({
    mutationFn: (name: string) => computersApi.create({ name }),
    meta: { success: (data) => `Created ${(data as { name: string }).name}` },
    onSuccess: (computer) => {
      setCreating(false)
      client.setQueryData(computerKey(computer.id), computer)
      void client.invalidateQueries({ queryKey: COMPUTERS_KEY })
      open(computer.id)
    },
  })
  const term = search.q ?? ''
  const backHref = narrow ? (term ? `${HREF}?q=${encodeURIComponent(term)}` : HREF) : undefined
  return (
    <ListPanePage
      nav={settingsNav(bootstrap, 'computers')}
      header={{
        title: 'Computers',
        subtitle:
          'A computer of your own where your agents work, with its own files, browser and Docker. It sleeps when idle and keeps what you left on it.',
        primaryAction: (
          <PrimaryActionButton
            action={{ label: 'New computer', onClick: () => setCreating(true) }}
          />
        ),
      }}
      list={
        <ComputersList
          computers={computers}
          pending={list.isPending}
          failed={list.isError}
          error={list.error}
          onRetry={() => void list.refetch()}
          selectedId={selected?.id}
          term={term}
          onTerm={(next) =>
            void navigate({
              search: (prev) => ({ ...prev, q: next || undefined }),
              replace: true,
              resetScroll: false,
            })
          }
          hrefFor={(id) => `${HREF}?computer=${encodeURIComponent(id)}`}
          onOpen={(id) => open(id)}
          onNew={() => setCreating(true)}
          phone={narrow}
        />
      }
      pane={
        selected ? (
          <ComputerDetail
            id={selected.id}
            computers={computers ?? []}
            backHref={backHref}
            fromHref={search.from}
            addSite={
              computerSiteLinkOn() && selected.id === search.computer ? search.add_site : undefined
            }
            onAddSiteDone={() =>
              void navigate({
                search: (prev) => ({ ...prev, add_site: undefined }),
                replace: true,
                resetScroll: false,
              })
            }
            onRemoved={() => open(undefined, false)}
          />
        ) : null
      }
      empty={
        <StateView
          state={list.isPending ? 'loading' : 'empty'}
          message={
            list.isPending
              ? 'Loading computer'
              : 'Pick a computer to see its screen, files and services.'
          }
        />
      }
      paneKey={selected?.id}
      recordOpen={selected !== undefined}
    >
      <NewComputerDialog
        open={creating}
        busy={create.isPending}
        taken={(computers ?? []).map((computer) => computer.name)}
        onCancel={() => setCreating(false)}
        onCreate={(name) => create.mutate(name)}
      />
    </ListPanePage>
  )
}
