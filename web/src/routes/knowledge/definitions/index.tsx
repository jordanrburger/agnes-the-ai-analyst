import { knowledgeNav } from '../../../features/knowledge/KnowledgeNav'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import {
  IndexPage,
  ResourceName,
  type Column,
  type FacetSelection,
  type IndexDisplay,
} from '../../../patterns'
import { findDefinition } from '../../../features/knowledge/definitions'
import {
  askAboutDefinition,
  definitionAside,
  definitionReportTarget,
} from '../../../features/knowledge/DefinitionBody'
import {
  HIDE_BELOW,
  StackedStatus,
  WIDTH,
  kindColumn,
  openOnPlainClick,
  statusColumn,
  textColumn,
  updatedColumn,
  withPanel,
} from '../../../features/knowledge/columns'
import { stripTitlePrefix } from '../../../features/knowledge/panelParts'
import { useTopicOf, withTopic } from '../../../features/knowledge/topicParts'
import { topicItemKey } from '../../../features/knowledge/TopicItemPanel'
import { useReportOrAsk } from '../../../features/knowledge/ReportOrAsk'
import { NothingFoundIn } from '../../../features/knowledge/NothingFoundIn'
import { useKnowledgeDefinitions } from '../../../features/knowledge/useDefinitions'
import {
  DEFINITION_ASK_PLACEHOLDER,
  DEFINITION_GROUPINGS,
  DEFINITION_ORDERINGS,
  KIND_SINGULAR,
  definitionAskSelection,
  definitionAskVocabulary,
  definitionFacets,
  definitionKind,
  fromDefinition,
  fromModel,
  type KnowledgeDefinitionRow,
} from '../../../features/knowledge/definitionGroups'
import { knowledgeHeader } from '../../../features/knowledge/tabs'
import { useFolded } from '../../../features/knowledge/useFolded'
import { useValidatedSearch } from '../../../useValidatedSearch'
import { useBrand } from '../../../brand'

interface DefinitionsSearch {
  q?: string
  sel?: string
  kind?: string
}

export const Route = createFileRoute('/knowledge/definitions/')({
  validateSearch: (raw: Record<string, unknown>): DefinitionsSearch => ({
    ...(typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}),
    ...(typeof raw.sel === 'string' && raw.sel !== '' ? { sel: raw.sel } : {}),
    ...(typeof raw.kind === 'string' && raw.kind !== '' ? { kind: definitionKind(raw.kind) } : {}),
  }),
  component: KnowledgeDefinitionsRoute,
})

const columnsFor = (
  onOpen: (row: KnowledgeDefinitionRow) => void,
  viewerId: string | null,
): Column<KnowledgeDefinitionRow>[] => [
  {
    id: 'name',
    header: 'Name',
    className: 'tw:w-full',
    cell: (row) => {
      const description = stripTitlePrefix(row.summary, row.name)
      return (
        <ResourceName
          kind={row.glyph}
          tone={row.tone}
          title={row.name}
          href={row.href}
          linkProps={row.definition ? openOnPlainClick(row, onOpen) : undefined}
          meta={description ? <span title={description}>{description}</span> : undefined}
          detail={<StackedStatus mark={row.mark} kind={row.kindLabel} />}
        />
      )
    },
  },
  kindColumn((row: KnowledgeDefinitionRow) => row.kindLabel, HIDE_BELOW.kind),
  statusColumn((row: KnowledgeDefinitionRow) => row.mark, null),
  textColumn(
    'owner',
    'Owner',
    (row: KnowledgeDefinitionRow) =>
      row.owner && viewerId !== null && row.ownerId === viewerId ? 'You' : row.owner,
    WIDTH.person,
    HIDE_BELOW.person,
  ),
  updatedColumn((row: KnowledgeDefinitionRow) => row.updated),
]

function KnowledgeDefinitionsRoute() {
  const brand = useBrand()
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const kindParam = search.kind
  const definitionsPage =
    kindParam === 'Certified query' ? 'answers' : kindParam === 'Model' ? 'models' : 'definitions'
  const [selection, setSelection] = useState<FacetSelection>({})
  useEffect(() => {
    setSelection({})
  }, [kindParam])
  const [grouping, setGrouping] = useState(DEFINITION_GROUPINGS[0]!.id)
  const [ordering, setOrdering] = useState(DEFINITION_ORDERINGS[0]!.id)
  const [folded, setFolded] = useFolded('definitions', [])

  const {
    definitions,
    models,
    rows: defs,
    usedFor,
    usagePending,
  } = useKnowledgeDefinitions(api, bootstrap, search.sel !== undefined)

  const rows = useMemo(
    () =>
      [
        ...defs.map((row) => fromDefinition(row, bootstrap.user.id)),
        ...(models.data?.models ?? []).map(fromModel),
      ].filter((row) =>
        kindParam
          ? row.kindLabel === kindParam
          : row.kindLabel !== KIND_SINGULAR.query && row.kindLabel !== KIND_SINGULAR.model,
      ),
    [defs, models.data, bootstrap.user.id, kindParam],
  )

  const report = useReportOrAsk(api)
  const topicOf = useTopicOf(api, bootstrap)
  const select = (key: string | undefined) =>
    void navigate({
      search: (previous) => ({ ...previous, sel: key }),
      replace: key === undefined,
      resetScroll: false,
    })
  const open = (row: KnowledgeDefinitionRow) =>
    row.definition ? select(row.key) : void navigate({ href: row.href })
  const selected = findDefinition(defs, search.sel)
  const panelHref = (key: string) => `/knowledge/definitions?sel=${encodeURIComponent(key)}`

  const display: IndexDisplay<KnowledgeDefinitionRow> = {
    grouping: { items: DEFINITION_GROUPINGS, value: grouping, onChange: setGrouping },
    ordering: { items: DEFINITION_ORDERINGS, value: ordering, onChange: setOrdering },
    onReset: () => {
      setGrouping(DEFINITION_GROUPINGS[0]!.id)
      setOrdering(DEFINITION_ORDERINGS[0]!.id)
    },
  }

  const pending = definitions.isPending || models.isPending
  const failed = definitions.isError && models.isError
  const partly = definitions.data?.failed ?? []

  return (
    <IndexPage
      header={knowledgeHeader(definitionsPage)}
      nav={knowledgeNav(api, bootstrap)}
      chrome="full"
      notice={
        partly.length > 0 ? <p>Some definitions could not load: {partly.join(', ')}.</p> : undefined
      }
      search={{
        label: 'Search definitions',
        placeholder: DEFINITION_ASK_PLACEHOLDER,
        value: search.q ?? '',
        onChange: (q) =>
          void navigate({
            search: { q: q.trim() === '' ? undefined : q },
            replace: true,
            resetScroll: false,
          }),
        searchText: (row) => row.searchText,
      }}
      ask={{
        vocabulary: definitionAskVocabulary(rows),
        apply: (intent) => {
          setSelection(definitionAskSelection(intent))
          void navigate({
            search: { q: intent.text || undefined },
            replace: true,
            resetScroll: false,
          })
        },
      }}
      facets={{
        label: 'Filter definitions',
        list: definitionFacets(rows).filter((f) => !kindParam || f.key !== 'kind'),
        selection,
        noun: 'definition',
        onChange: setSelection,
      }}
      display={display}
      aside={withTopic(
        definitionAside({
          row: selected,
          ctx: {
            api,
            rows: defs,
            usedIn: selected ? usedFor(selected) : [],
            usagePending,
            hrefFor: (key) => panelHref(key),
            onOpen: select,
            viewerId: bootstrap.user.id,
          },
          onClose: () => select(undefined),
          report: report.open,
        }),
        selected ? topicOf(topicItemKey.definition(selected.key)) : undefined,
      )}
      query={{
        data: pending ? undefined : rows,
        isPending: pending,
        isError: failed,
        error: definitions.error,
      }}
      body={{
        columns: withPanel(columnsFor(open, bootstrap.user.id), Boolean(search.sel)),
        rowKey: (row: KnowledgeDefinitionRow) => row.key,
        rowActions: {
          menu: (row: KnowledgeDefinitionRow) => [
            ...(row.definition
              ? [
                  { label: 'Open', onSelect: () => select(row.key) },
                  { label: 'Open full page', href: row.href },
                  {
                    label: `Ask ${brand.full} about it`,
                    onSelect: () => askAboutDefinition(row.definition!),
                  },
                  {
                    label: 'Report or ask',
                    onSelect: () => report.open(definitionReportTarget(row.definition!)),
                  },
                ]
              : [{ label: 'Open', href: row.href }]),
          ],
          label: (row: KnowledgeDefinitionRow) => `Actions for ${row.name}`,
        },
        onRowActivate: open,
        selectedKey: selected?.key ?? search.sel ?? null,
        sharedCells: true,
        hideLoneHeader: true,
        collapsed: folded,
        onCollapsedChange: setFolded,
        messages: {
          loading: 'Loading definitions',
          empty: {
            title: 'Nothing in the semantic layer yet',
            message:
              'Metrics, glossary terms, certified queries and semantic models show up here once someone adds them.',
          },
          nothingFound: <NothingFoundIn tab="definitions" term={search.q ?? ''} />,
          failed: 'The semantic layer could not load. Reload the page to try again.',
        },
      }}
    >
      {report.dialog}
    </IndexPage>
  )
}
