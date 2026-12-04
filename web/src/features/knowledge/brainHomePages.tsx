import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { Bootstrap } from '../../bootstrap'
import { brandNames } from '../../brand'
import {
  IndexCardLink,
  IndexSection,
  QUICK_FILTER_THRESHOLD,
  formatTimestamp,
  type Column,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { brainHomeOn } from './brainHomeSwitch'

export interface BrainPage {
  id: string
  name: string
  summary: string | null
  pages: number
  updatedAt: string | null
  href: string
}

const BRAIN_PAGES_KEY = ['knowledge', 'brain-home', 'brain-pages'] as const
const TITLE_PREFIX = 'Brain · '
const COLUMNS: Column<BrainPage>[] = [{ id: 'name', header: 'Brain page', cell: (p) => p.name }]

export const brainPagesOn = (bootstrap: Pick<Bootstrap, 'switches' | 'nav'>) =>
  brainHomeOn(bootstrap) && bootstrap.nav?.can.brain_pages === true

export function useBrainPages(api: ApiClient, bootstrap: Pick<Bootstrap, 'switches' | 'nav'>) {
  return useQuery({
    queryKey: BRAIN_PAGES_KEY,
    queryFn: async (): Promise<BrainPage[]> => {
      const page = await unwrap(
        api.GET('/api/artifacts', {
          params: {
            query: {
              origin: 'brain',
              is_space: true,
              view: 'all',
              include_trashed: false,
              sort: 'title',
              limit: 200,
            },
          },
        }),
      )
      return page.data.map((row) => {
        const title = (row.title ?? '').trim()
        return {
          id: row.id,
          name: title.startsWith(TITLE_PREFIX) ? title.slice(TITLE_PREFIX.length) : title,
          summary: row.head_summary ?? null,
          pages: row.space_member_count ?? 0,
          updatedAt: row.updated_at ?? null,
          href: `/artifacts/${encodeURIComponent(row.id)}`,
        }
      })
    },
    enabled: brainPagesOn(bootstrap),
    staleTime: 60_000,
  })
}

export const brainPageFor = (pages: readonly BrainPage[] | undefined, name: string) =>
  pages?.find((p) => p.name.toLowerCase() === name.trim().toLowerCase())

const detailOf = (page: BrainPage) =>
  [
    pluralize(page.pages, 'page'),
    page.updatedAt ? `updated ${formatTimestamp(page.updatedAt, { dateOnly: true })}` : null,
  ]
    .filter(Boolean)
    .join(' · ')

export function BrainHomePages({
  api,
  bootstrap,
  term,
  onTermChange,
}: {
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'switches' | 'nav' | 'instance'>
  term: string
  onTermChange: (term: string) => void
}) {
  const navigate = useNavigate()
  const pages = useBrainPages(api, bootstrap)
  const rows = pages.data ?? []
  const brand = brandNames(bootstrap.instance).short
  if (!brainPagesOn(bootstrap) || (pages.isSuccess && rows.length === 0)) return null
  return (
    <IndexSection
      title="Brain pages"
      meta={`One per domain, written from its facts and kept up to date as ${brand} learns. ${brand} reads them when it answers you.`}
      query={pages}
      search={
        rows.length > QUICK_FILTER_THRESHOLD
          ? {
              label: 'Search Brain pages',
              placeholder: 'Search Brain pages',
              value: term,
              onChange: onTermChange,
              searchText: (p: BrainPage) => [p.name, p.summary ?? ''],
            }
          : undefined
      }
      body={{
        columns: COLUMNS,
        rowKey: (p: BrainPage) => p.id,
        view: 'cards',
        card: (p: BrainPage) => (
          <IndexCardLink
            href={p.href}
            title={p.name}
            description={p.summary ?? undefined}
            detail={detailOf(p)}
            onActivate={() => void navigate({ href: p.href })}
          />
        ),
        onRowActivate: (p: BrainPage) => void navigate({ href: p.href }),
        messages: {
          loading: 'Loading Brain pages',
          empty: 'No Brain pages reach you yet.',
          nothingFound: 'No Brain page matches.',
          failed: 'Brain pages could not load. Reload the page to try again.',
        },
      }}
    />
  )
}
