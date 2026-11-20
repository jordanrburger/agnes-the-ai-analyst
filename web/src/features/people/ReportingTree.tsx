import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useId, useMemo, useRef, type ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { ListRow, Note, StateView } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { usePaneSectionTag } from '../../patterns/PaneHost'
import { SectionCard } from '../../patterns/SectionCard'
import { peopleApi, personKey } from './api'
import { linesMissing, linesName, personName, type LinesNode } from './model'
import { OrgChart, type OrgChartTop } from '../../patterns/OrgChart'
import {
  EXPAND_CARD_LIMIT,
  collapseAllState,
  expandAllState,
  mergeOpen,
  stubPlan,
} from '../../patterns/orgChartLayout'
import { lensNoun, lensOn, toChartTree } from './orgChartNodes'
import { expandNotice } from './expandNotice'
import { GroupLensPicker } from './GroupLensPicker'
import { ReportingChartControls } from './ReportingChartControls'
import { REVEAL_PAGE, personId, useReportingLines } from './useReportingLines'
import { emptyAdminAction } from './PeopleIndex'
import { NOT_IN_DIRECTORY_PARAM, unitListHref, type PeopleGroup } from './peopleView'

export type ReportingLinesShow = 'people' | 'agents'

const FIND_LIMIT = 8
const RETRY_LABEL = 'These people could not be loaded. Press Enter to try again.'
const OUTSIDE_HREF = unitListHref(NOT_IN_DIRECTORY_PARAM)

function missingParam(error: unknown): string | undefined {
  if (!(error instanceof ApiError) || error.status !== 404) return undefined
  const detail = error.detail
  return detail && typeof detail === 'object' && 'param' in detail
    ? String((detail as { param: unknown }).param)
    : undefined
}

function failedMessage(error: unknown): string {
  return `These people could not be loaded. ${humanError(error)}`
}

function viewUnavailable(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 409) return false
  const detail = error.detail
  return (
    typeof detail === 'object' &&
    detail !== null &&
    'error' in detail &&
    (detail as { error: unknown }).error === 'reporting_lines_view_unavailable'
  )
}

function groupGone(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 404) return false
  const detail = error.detail
  return (
    typeof detail === 'object' &&
    detail !== null &&
    'error' in detail &&
    (detail as { error: unknown }).error === 'people_group_not_found'
  )
}

function status(error: unknown): number | undefined {
  return error instanceof ApiError ? error.status : undefined
}

async function findPeople(term: string): Promise<PersonOption[]> {
  const found = await peopleApi.search({ q: term, limit: FIND_LIMIT })
  return found.data
    .filter((row) => row.kind === 'person' && row.email)
    .map((row) => ({ id: row.email ?? row.key, email: row.email ?? row.key, name: row.name }))
}

export function ReportingTree({
  show,
  views,
  group,
  accessGroup,
  unit,
  filter,
  onAgents,
  selected,
  onOpenPerson,
  onOpenAgent,
  onClearGroup,
  onAccessGroup,
  levels,
  from,
  focus,
  viewer,
  isAdmin,
  onLevels,
  onResetDisplay,
  onFrom,
  onFocus,
  onFind,
}: {
  show: ReportingLinesShow
  views?: ReactNode
  group?: PeopleGroup
  accessGroup?: string
  unit?: string
  filter?: ReactNode
  onAgents?: (shown: boolean) => void
  selected?: string
  onOpenPerson?: (email: string) => void
  onOpenAgent?: (id: string) => void
  onClearGroup?: () => void
  onAccessGroup?: (id: string | undefined) => void
  levels: number
  from: string | undefined
  focus: string | undefined
  viewer: string | undefined
  isAdmin: boolean
  onLevels: (levels: number) => void
  onResetDisplay?: () => void
  onFrom: (email: string | undefined) => void
  onFocus: (email: string | undefined) => void
  onFind: (email: string) => void
}) {
  const startCard = useQuery({
    queryKey: personKey(from ?? ''),
    queryFn: () => peopleApi.person(from ?? ''),
    enabled: Boolean(from),
  })
  const above = startCard.data?.manager ?? undefined
  const findId = useId()
  const sectionTag = usePaneSectionTag()
  const includeAgents = show === 'agents'
  const lens = { group, accessGroup, unit }
  const {
    first,
    tree,
    resetKey,
    loading,
    failed,
    lastPage,
    isOpen,
    request,
    moreRoots,
    toggle,
    setToggled,
    siblings,
    setSiblings,
    full,
    setFull,
    expandLimit,
    setExpandLimit,
    focusId,
    you,
    path,
    paths,
    reveal,
    revealed,
    revealing,
    revealFailed,
    retryReveal,
    highlightTotal,
  } = useReportingLines({
    includeAgents,
    from,
    focus,
    viewer,
    depth: levels - 1,
    highlight: group,
    accessGroup,
    unit,
  })
  useEffect(() => {
    if (!focus || !focusId) return
    document
      .querySelector<HTMLElement>(`[data-chart-id="${CSS.escape(focusId)}"]`)
      ?.focus({ preventScroll: true })
  }, [focus, focusId])

  const openRef = useRef({ person: onOpenPerson, agent: onOpenAgent })
  openRef.current = { person: onOpenPerson, agent: onOpenAgent }
  const canOpen = onOpenPerson !== undefined
  const canOpenAgent = onOpenAgent !== undefined
  const opener = useMemo(
    () => (canOpen ? (email: string) => openRef.current.person?.(email) : undefined),
    [canOpen],
  )
  const agentOpener = useMemo(
    () => (canOpenAgent ? (id: string) => openRef.current.agent?.(id) : undefined),
    [canOpenAgent],
  )
  const chartTree = useMemo(
    () =>
      toChartTree(tree, you, isOpen, {
        group,
        accessGroup,
        unit,
        onOpenPerson: opener,
        onOpenAgent: agentOpener,
      }),
    [tree, you, isOpen, group, accessGroup, unit, opener, agentOpener],
  )
  const stubs = useMemo(() => {
    if (full) return undefined
    if (paths) return stubPlan(chartTree, paths.chains, new Set(siblings))
    return path.size > 1 ? stubPlan(chartTree, [[...path]], new Set(siblings)) : undefined
  }, [full, paths, path, chartTree, siblings])
  const expansion = expandLimit > 0 ? expandAllState(chartTree, expandLimit) : undefined
  const advance = useRef<() => void>(() => undefined)
  advance.current = () => {
    if (!expansion) return
    setToggled((prev) => mergeOpen(prev, expansion.open))
    expansion.load
      .filter((id) => !loading.has(id) && !failed.has(id))
      .forEach((id) => request({ id }))
  }
  useEffect(() => {
    if (expandLimit > 0) advance.current()
  }, [expandLimit, tree.nodes.size])
  if (first.isPending) return <StateView state="loading" message="Loading the org chart" />
  if (first.isError) {
    const missing = missingParam(first.error)
    if (missing === 'focus' || missing === 'root')
      return (
        <StateView
          state="nothing_found"
          message={`${(missing === 'focus' ? focus : from) ?? ''} is not in the reporting lines. Open their card from People, or start from the top.`}
          action={
            <Button
              onClick={() => {
                onFocus(undefined)
                onFrom(undefined)
              }}
            >
              From the top
            </Button>
          }
        />
      )
    if (groupGone(first.error))
      return (
        <StateView
          state="nothing_found"
          message="That group is not shown in People any more. Choose another group."
          action={
            <>
              {onAccessGroup && <GroupLensPicker onChange={onAccessGroup} />}
              {onClearGroup && <Button onClick={onClearGroup}>Clear the group</Button>}
            </>
          }
        />
      )
    if (viewUnavailable(first.error))
      return (
        <StateView
          state="nothing_found"
          message="You are not in the directory yet, so there is no unit of yours to highlight. Pick a unit in Filter, or show everyone."
          action={onClearGroup ? <Button onClick={onClearGroup}>Show everyone</Button> : undefined}
        />
      )
    if (status(first.error) === 422 && focus && from)
      return (
        <StateView
          state="nothing_found"
          message={`${focus ?? ''} is not under ${from ?? ''} in the reporting lines.`}
          action={<Button onClick={() => onFrom(undefined)}>Open their line from the top</Button>}
        />
      )
    return (
      <StateView
        state="failed"
        message={`The org chart could not be loaded. ${humanError(first.error)}`}
        action={<Button onClick={() => void first.refetch()}>Try again</Button>}
      />
    )
  }
  const outside = first.data.outside_directory_count
  if (first.data.directory_empty || tree.roots.length === 0)
    return (
      <StateView
        state="empty"
        size="page"
        title="Nobody is in the directory yet"
        message={
          isAdmin
            ? 'Import an HR export or connect the identity provider in Admin → Directory; reporting lines follow each person’s manager.'
            : 'An admin imports an HR export or connects the identity provider; reporting lines follow each person’s manager.'
        }
        action={isAdmin ? emptyAdminAction() : undefined}
      />
    )

  const start = from ? tree.nodes.get(personId(from)) : undefined
  const top = tree.roots.length === 1 ? tree.nodes.get(tree.roots[0] ?? '') : undefined
  const startName = start ?? top
  const startLabel = startName ? linesName(startName) : 'the top'
  const rootsTotal = from ? tree.roots.length : first.data.roots_total
  const rootsMissing = from ? 0 : Math.max(0, rootsTotal - tree.roots.length)
  const goTop = () => {
    onFocus(undefined)
    onFrom(undefined)
  }
  const collapseAll = () => {
    setFull(false)
    setExpandLimit(0)
    setSiblings([])
    setToggled(paths ? {} : collapseAllState(chartTree, path))
  }
  const expandAll = () => {
    setFull(true)
    setExpandLimit(EXPAND_CARD_LIMIT)
  }
  const expandMore = () => setExpandLimit((limit) => limit + EXPAND_CARD_LIMIT)
  const notice =
    expansion?.stopped && loading.size === 0 ? (
      <Note tone="neutral" role="status" actions={[{ label: 'Expand more', onClick: expandMore }]}>
        {expandNotice(expansion.shown, first.data?.total ?? expansion.shown, includeAgents)}
      </Note>
    ) : null
  const openStub = (node: LinesNode) => {
    setSiblings((prev) => (prev.includes(node.id) ? prev : [...prev, node.id]))
    if (linesMissing(node, tree) > 0) request(node)
  }
  const moreAtTop = Math.min(rootsMissing, 50)
  const topMore: OrgChartTop | undefined =
    lastPage?.isPending || lastPage?.isError || moreAtTop > 0
      ? {
          moreLabel: `Show ${formatNumber(moreAtTop)} more at the top`,
          loadingLabel: 'Loading more people at the top',
          busy: Boolean(lastPage?.isPending),
          error: lastPage?.isError ? failedMessage(lastPage.error) : undefined,
          onMore: moreRoots,
        }
      : undefined
  const mine =
    viewer && you && !first.data.viewer_outside_directory
      ? { id: you, label: 'My place', onFar: () => onFocus(viewer) }
      : undefined
  const active = focusId ?? (!paths && you && tree.nodes.has(you) ? you : undefined)
  const [one, many] = lensNoun(lens)
  const where =
    [
      unit ? `in ${unit}` : group === 'my_unit' ? 'in your unit' : undefined,
      from ? `from ${startLabel} down` : undefined,
    ]
      .filter(Boolean)
      .join(' ') || 'in the company'
  const summary = lensOn(lens) ? (
    revealFailed ? (
      <span>
        {'The paths could not be opened. '}
        <Button variant="inline" onClick={retryReveal}>
          Try again
        </Button>
      </span>
    ) : highlightTotal === 0 ? (
      <span>{`No ${many} ${where} that you can see.`}</span>
    ) : (
      <span>
        {`${pluralize(highlightTotal, one, many)} ${where}`}
        {revealed < highlightTotal && (
          <>
            {` · the first ${formatNumber(revealed)} shown · `}
            {revealing ? (
              'Opening the paths…'
            ) : (
              <Button variant="inline" onClick={() => reveal(revealed)}>
                {`Show the next ${formatNumber(Math.min(REVEAL_PAGE, highlightTotal - revealed))}`}
              </Button>
            )}
          </>
        )}
      </span>
    )
  ) : group === 'access_group' ? (
    <span>Pick a group to light up its members.</span>
  ) : undefined

  return (
    <SectionCard
      id="org-chart"
      title="Org chart"
      titleAs={sectionTag}
      description={
        <>
          {first.data.viewer_outside_directory &&
            !focus &&
            !from &&
            'You are not in the directory yet, so the tree opens from the top. '}
          A card is a person; <b>Agent</b> marks an agent under the person who answers for it and{' '}
          <b>Agent-led</b> an agent that leads a unit. Open a card to see who sits under it; arrow
          keys follow the drawing and Enter opens the person.
        </>
      }
    >
      <div className="index-toolbar">
        {views}
        <div className="index-toolbar__search">
          <PersonPicker
            id={findId}
            source="reporting-lines"
            search={findPeople}
            aria-label="Find a person"
            placeholder="Find a person…"
            onChange={(person) => {
              if (person) onFind(person.email)
            }}
          />
        </div>
      </div>
      <ReportingChartControls
        startLabel={startLabel}
        from={Boolean(from)}
        up={
          from && above ? { name: personName(above), onUp: () => onFrom(above.email) } : undefined
        }
        filter={filter}
        accessGroup={
          group === 'access_group' && onAccessGroup
            ? { value: accessGroup, onChange: onAccessGroup }
            : undefined
        }
        levels={levels}
        agents={includeAgents}
        onAgents={onAgents}
        onTop={goTop}
        onExpandAll={expandAll}
        onCollapseAll={collapseAll}
        onLevels={onLevels}
        onResetDisplay={onResetDisplay}
      />
      {notice}
      <OrgChart
        label="Org chart"
        tree={chartTree}
        isOpen={isOpen}
        onToggle={(id, open) => {
          const node = tree.nodes.get(id)
          if (node) toggle(node, open)
        }}
        onLoadMore={(id) => request({ id })}
        loading={loading}
        failed={new Map([...failed].map(([id, error]) => [id, failedMessage(error)]))}
        retryLabel={RETRY_LABEL}
        path={path}
        active={active}
        start={from ? personId(from) : undefined}
        resetKey={resetKey}
        stubs={stubs}
        onStub={(id) => {
          const node = tree.nodes.get(id)
          if (node) openStub(node)
        }}
        top={topMore}
        mine={mine}
        exportName="org-chart"
        exportAgentsLabel={includeAgents ? 'Agents' : undefined}
        summary={summary}
        selected={selected}
        lensOn={lensOn(lens)}
        fit={lensOn(lens)}
      />
      {outside > 0 && !from && (
        <ListRow
          muted
          href={OUTSIDE_HREF}
          title={`${pluralize(outside, 'person has', 'people have')} an account but ${pluralWord(outside, 'is', 'are')} not in the directory`}
        />
      )}
    </SectionCard>
  )
}
