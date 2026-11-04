import { createFileRoute } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import { sectionTabsFor } from '../../../bootstrap'
import {
  IndexPage,
  IndexSection,
  KindTile,
  Note,
  SectionTabs,
  sharedSection,
  type FacetSelection,
} from '../../../patterns'
import { OVERVIEW_KEY, accessApi } from '../../../features/admin-access/api'
import { RESOURCE_COLUMNS, kindGroups } from '../../../features/admin-access/columns'
import {
  buildSections,
  findRow,
  resourceFacets,
  kindGlyph,
  packagesHolding,
  reachText,
  resourceSearchText,
  withFoundItems,
  withOwnerNames,
  type ResourceRow,
} from '../../../features/admin-access/model'
import { ACCESS_HEADER } from '../../../features/admin-access/header'
import { ResourceHolders, ShareButton } from '../../../features/admin-access/ResourceHolders'

const FACET_KEYS = ['kind', 'reach', 'tier', 'origin'] as const
type FacetKey = (typeof FACET_KEYS)[number]

type ResourcesSearch = { q?: string; resource?: string; share?: string } & Partial<
  Record<FacetKey, string>
>

const nonEmpty = (raw: unknown) => (typeof raw === 'string' && raw !== '' ? raw : undefined)

function validateSearch(raw: Record<string, unknown>): ResourcesSearch {
  const out: ResourcesSearch = {}
  for (const key of ['q', 'resource', 'share', ...FACET_KEYS] as const) {
    const value = nonEmpty(raw[key])
    if (value !== undefined) out[key] = value
  }
  return out
}

function selectionOf(search: ResourcesSearch): FacetSelection {
  const sel: Record<string, string[]> = {}
  for (const key of FACET_KEYS) {
    const raw = search[key]
    if (raw) sel[key] = raw.split(',').filter(Boolean)
  }
  return sel
}

export const Route = createFileRoute('/admin/access/resources')({
  validateSearch,
  component: AccessResourcesRoute,
})

function AccessResourcesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => accessApi(api), [api])
  const queryClient = useQueryClient()
  const overview = useQuery({ queryKey: OVERVIEW_KEY, queryFn: client.overview })
  const navigate = Route.useNavigate()
  const search = Route.useSearch()
  const setSearch = (next: ResourcesSearch) =>
    void navigate({ resetScroll: false, search: (prev) => ({ ...prev, ...next }), replace: true })
  const selection = useMemo(() => selectionOf(search), [search])
  const term = (search.q ?? '').trim()
  const searchesFiles = Boolean(overview.data?.resources.some((r) => r.type_key === 'corpus_file'))
  const files = useQuery({
    queryKey: ['admin-access-file-search', term],
    queryFn: () => client.searchResources('corpus_file', term),
    enabled: searchesFiles && term.length >= 2 && term.length <= 200,
  })
  const baseSections = useMemo(
    () => (overview.data ? buildSections(overview.data) : []),
    [overview.data],
  )
  const owners = useMemo(
    () =>
      [
        ...new Set(
          baseSections.flatMap((s) => s.rows.map((r) => r.owner.toLowerCase()).filter(Boolean)),
        ),
      ].sort(),
    [baseSections],
  )
  const people = useQuery({
    queryKey: ['admin-access-people', owners],
    queryFn: () => client.peopleNames(owners),
    enabled: owners.length > 0,
    staleTime: 5 * 60_000,
  })
  const sections = useMemo(
    () =>
      overview.data
        ? withOwnerNames(
            withFoundItems(overview.data, baseSections, 'corpus_file', files.data ?? []),
            people.data,
          )
        : [],
    [overview.data, baseSections, files.data, people.data],
  )
  const facets = useMemo(() => resourceFacets(sections), [sections])
  // One level of headers: each type is its own section, in family order. Two
  // stacked levels (Knowledge › Collections) drew identically and read as one.
  const typeSections = useMemo(
    () =>
      sections.flatMap((family) =>
        kindGroups(family.rows).map((group) => ({
          key: group.key,
          name: String(group.label),
          about: typeof group.hint === 'string' ? group.hint : '',
          rows: group.rows,
        })),
      ),
    [sections],
  )
  const selected = findRow(sections, search.resource)
  const handoffTable = search.resource?.startsWith('table:') ? search.resource.slice(6) : null
  const containing =
    handoffTable && overview.data ? packagesHolding(overview.data, handoffTable) : []
  const refresh = () => queryClient.invalidateQueries({ queryKey: OVERVIEW_KEY })
  const failed = overview.error ? 'Failed to load access: ' + overview.error.message : undefined
  const truncated = overview.data?.resources
    .find((r) => r.type_key === 'corpus_file')
    ?.blocks.some((b) => b.items_truncated === true)

  const open = (row: ResourceRow) => setSearch({ resource: row.key, share: undefined })

  return (
    <IndexPage<ResourceRow>
      header={ACCESS_HEADER}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/access/resources')} />}
      notice={
        files.isError || handoffTable || truncated ? (
          <>
            {files.isError && (
              <Note tone="warn">
                Searching files beyond the preview failed, so files outside it are not listed.
                Search again to retry.
              </Note>
            )}
            {handoffTable ? (
              <Note
                tone="neutral"
                heading={
                  containing.length > 0
                    ? `${handoffTable} reaches people through ${containing.length === 1 ? 'one data package' : `${containing.length} data packages`}`
                    : `${handoffTable} is in no data package`
                }
                actions={[
                  { label: 'Show everything', onClick: () => setSearch({ resource: undefined }) },
                ]}
              >
                {containing.length > 0
                  ? `Grant the package, not the table: ${containing.map((row) => `${row.name} (${reachText(row).toLowerCase()})`).join(', ')}.`
                  : 'No analyst receives it until it is in a data package. Put it in one in Data, then share the package.'}
              </Note>
            ) : truncated ? (
              <Note tone="neutral">
                Files: showing granted files and a preview of the rest. Search finds a file by name.
              </Note>
            ) : null}
          </>
        ) : undefined
      }
      sharedToolbar={{
        search: {
          label: 'Search everything that can be granted',
          placeholder: 'Search resources…',
          value: search.q ?? '',
          onChange: (q) => setSearch({ q: q === '' ? undefined : q }),
        },
        facets: {
          label: 'Filter what can be granted',
          selection,
          onChange: (next) =>
            setSearch(
              Object.fromEntries(
                FACET_KEYS.map((k) => [k, (next[k] ?? []).length ? next[k]!.join(',') : undefined]),
              ),
            ),
        },
        sections: typeSections.map((family) =>
          sharedSection({
            id: family.key,
            name: family.name,
            noun: 'item',
            rows: family.rows,
            isPending: overview.isPending,
            isError: overview.isError,
            facets,
            searchText: resourceSearchText,
          }),
        ),
      }}
      sections={
        <>
          {typeSections.map((family) => (
            <IndexSection<ResourceRow>
              key={family.key}
              className="index-section--shared-columns"
              title={family.about ? <span title={family.about}>{family.name}</span> : family.name}
              sectionId={family.key}
              query={{
                data: family.rows,
                isPending: overview.isPending,
                isError: overview.isError,
                error: overview.error,
              }}
              nothingFound={`Nothing in ${family.name} matches your search or filters.`}
              body={{
                columns: RESOURCE_COLUMNS,
                rowKey: (row) => row.key,
                tableExtraClassName: 'data-table--stack',
                selectedKey: selected?.key,
                onRowActivate: open,
                messages: { loading: 'Loading access…', empty: '', failed },
              }}
            />
          ))}
        </>
      }
      aside={{
        open: selected !== undefined,
        label: 'Who has it',
        onClose: () => setSearch({ resource: undefined, share: undefined }),
        title: selected?.name ?? '',
        subtitle: selected ? `${selected.typeDisplay} · ${reachText(selected)}` : undefined,
        lead: selected ? <KindTile kind={kindGlyph(selected.type)} size={32} /> : undefined,
        focusKey: selected?.key,
        bar: selected
          ? {
              buttons: <ShareButton onClick={() => setSearch({ share: '1' })} />,
            }
          : undefined,
        content:
          selected && overview.data ? (
            <ResourceHolders
              row={selected}
              groups={overview.data.groups}
              accountTotal={overview.data.account_total}
              client={client}
              sharing={search.share === '1'}
              onSharingChange={(on) => setSearch({ share: on ? '1' : undefined })}
              refresh={refresh}
            />
          ) : null,
      }}
    />
  )
}
