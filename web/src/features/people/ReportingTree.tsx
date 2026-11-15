import { Button } from '@keboola/design'
import { useEffect, useId, useMemo, useRef } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { AppLink, ListRow, Note, StateView } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { usePaneSectionTag } from '../../patterns/PaneHost'
import { SectionCard } from '../../patterns/SectionCard'
import { useNarrow } from '../../patterns/useNarrow'
import { peopleApi } from './api'
import { ReportingFocus } from './FocusView'
import { linesChain, linesMissing, linesName, personHref, type LinesNode } from './model'
import { OrgChart, type OrgChartTop } from '../../patterns/OrgChart'
import {
  EXPAND_CARD_LIMIT,
  collapseAllState,
  expandAllState,
  mergeOpen,
  stubPlan,
} from '../../patterns/orgChartLayout'
import { toChartTree } from './orgChartNodes'
import { expandNotice } from './expandNotice'
import { ReportingChartControls, StartChip } from './ReportingChartControls'
import { personId, useReportingLines } from './useReportingLines'
import { emptyAdminAction } from './PeopleIndex'
import { NOT_IN_DIRECTORY_PARAM } from './UnitTreePane'
import { unitsViewHref } from './peopleView'

export type ReportingLinesShow = 'people' | 'agents'
export type ReportingLinesLayout = 'chart' | 'focus'

const FIND_LIMIT = 8
const RETRY_LABEL = 'These people could not be loaded. Press Enter to try again.'
const OUTSIDE_HREF = unitsViewHref(NOT_IN_DIRECTORY_PARAM)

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
  layout,
  levels,
  from,
  focus,
  viewer,
  isAdmin,
  onLayout,
  onLevels,
  onFrom,
  onFocus,
  onFind,
}: {
  show: ReportingLinesShow
  layout: ReportingLinesLayout | undefined
  levels: number
  from: string | undefined
  focus: string | undefined
  viewer: string | undefined
  isAdmin: boolean
  onLayout: (layout: ReportingLinesLayout | undefined) => void
  onLevels: (levels: number) => void
  onFrom: (email: string | undefined) => void
  onFocus: (email: string | undefined) => void
  onFind: (email: string) => void
}) {
  const findId = useId()
  const narrow = useNarrow()
  const sectionTag = usePaneSectionTag()
  const chart = (layout ?? (narrow ? 'focus' : 'chart')) === 'chart'
  const includeAgents = show === 'agents'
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
  } = useReportingLines({
    includeAgents,
    from,
    focus,
    viewer,
    depth: chart ? levels - 1 : from ? 1 : 0,
  })
  useEffect(() => {
    if (!focus || !focusId) return
    document
      .querySelector<HTMLElement>(`[data-chart-id="${CSS.escape(focusId)}"]`)
      ?.focus({ preventScroll: true })
  }, [focus, focusId])

  const chartTree = useMemo(() => toChartTree(tree, you, isOpen), [tree, you, isOpen])
  const stubs = useMemo(
    () =>
      chart && !full && path.size > 1
        ? stubPlan(chartTree, [...path], new Set(siblings))
        : undefined,
    [chart, full, path, chartTree, siblings],
  )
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
  if (first.isPending) return <StateView state="loading" message="Loading reporting lines" />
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
    if (status(first.error) === 422)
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
        message={`The reporting lines could not be loaded. ${humanError(first.error)}`}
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
  const anchor = focusId ? tree.nodes.get(focusId) : startName
  const correctionHref =
    anchor?.kind === 'person' && anchor.email ? personHref(anchor.email) : undefined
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
    setToggled(collapseAllState(chartTree, path))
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
  const crumbs = linesChain(tree, focusId ?? you).flatMap((id) => {
    const node = tree.nodes.get(id)
    return node ? [{ id, label: linesName(node) }] : []
  })
  const mine =
    viewer && you && !first.data.viewer_outside_directory
      ? { id: you, label: 'My place', onFar: () => onFind(viewer) }
      : undefined
  const active = focusId ?? (you && tree.nodes.has(you) ? you : undefined)

  return (
    <SectionCard
      id="reporting-lines"
      title="Reporting lines"
      titleAs={sectionTag}
      description={
        <>
          {first.data.viewer_outside_directory &&
            !focus &&
            !from &&
            'You are not in the directory yet, so the tree opens from the top. '}
          A card is a person; <b>Agent</b> marks an agent under the person who answers for it and{' '}
          <b>Agent-led</b> an agent that leads a unit. A collapsed card says how many sit under it;
          open it to load them.{' '}
          {chart
            ? 'Arrow keys follow the drawing: Up to the manager, Down to the first report (it opens a closed card), Left and Right between colleagues, Shift+Up closes a card, Enter opens the person. '
            : 'Click a card to move the view to that person. '}
          A line is wrong?{' '}
          {correctionHref ? (
            <AppLink href={correctionHref}>Report a correction</AppLink>
          ) : (
            'Open the person’s card and choose Report a correction'
          )}
          .
        </>
      }
      actions={
        <div className="org-chart__actions">
          <Button
            variant="secondary"
            size="small"
            onClick={() => onLayout(chart ? 'focus' : 'chart')}
          >
            {chart ? 'Show focus view' : 'Show as chart'}
          </Button>
        </div>
      }
    >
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
      {chart ? (
        <>
          <ReportingChartControls
            startLabel={startLabel}
            fromTop={Boolean(from || focus)}
            levels={levels}
            onTop={goTop}
            onExpandAll={expandAll}
            onCollapseAll={collapseAll}
            onLevels={onLevels}
          />
          {notice}
          <OrgChart
            label="Reporting lines"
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
            crumbs={crumbs}
            crumbsLabel="Reporting chain"
            onCrumb={(id) => {
              const node = tree.nodes.get(id)
              if (node) onFind(node.email ?? node.id)
            }}
            mine={mine}
            exportName="reporting-lines"
          />
        </>
      ) : (
        <>
          <div className="org-chart__start">
            <StartChip startLabel={startLabel} fromTop={Boolean(from || focus)} onTop={goTop} />
          </div>
          <ReportingFocus
            tree={tree}
            focusId={focusId}
            you={you}
            show={show}
            levels={levels}
            loading={loading}
            failed={failed}
            onLoadAll={request}
            rootsMissing={rootsMissing}
            rootsLoading={Boolean(lastPage?.isPending)}
            rootsError={lastPage?.isError ? lastPage.error : undefined}
            onMoreRoots={moreRoots}
          />
        </>
      )}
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
