import { Button } from '@keboola/design'
import { useQueries, useQuery } from '@tanstack/react-query'
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { AppLink, ListRow, StateView } from '../../patterns'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { SectionCard } from '../../patterns/SectionCard'
import { linesKey, peopleApi, reportingLines, type LinesQuery } from './api'
import { LinesTree } from './LinesTree'
import {
  linesChain,
  linesName,
  linesOpenByDefault,
  mergeLines,
  personHref,
  type LinesAnswer,
  type LinesNode,
} from './model'
import { emptyAdminAction } from './PeopleIndex'
import { NOT_IN_DIRECTORY_PARAM } from './UnitTreePane'

export type ReportingLinesShow = 'people' | 'agents'

const FIND_LIMIT = 8
const ROOTS_PAGE = 50
const OUTSIDE_HREF = `/people/units?unit=${encodeURIComponent(NOT_IN_DIRECTORY_PARAM)}`

type FirstAnswer = LinesAnswer & { viewerOutside: boolean }

function personId(email: string): string {
  return `person:${email.trim().toLowerCase()}`
}

function status(error: unknown): number | undefined {
  return error instanceof ApiError ? error.status : undefined
}

function missingParam(error: unknown): string | undefined {
  if (!(error instanceof ApiError) || error.status !== 404) return undefined
  const detail = error.detail
  return detail && typeof detail === 'object' && 'param' in detail
    ? String((detail as { param: unknown }).param)
    : undefined
}

async function firstAnswer(query: LinesQuery, implicitFocus: boolean): Promise<FirstAnswer> {
  try {
    return { ...(await reportingLines(query)), viewerOutside: false }
  } catch (error) {
    if (implicitFocus && missingParam(error) === 'focus')
      return { ...(await reportingLines({ ...query, focus: undefined })), viewerOutside: true }
    throw error
  }
}

async function findPeople(term: string): Promise<PersonOption[]> {
  const found = await peopleApi.search({ q: term, limit: FIND_LIMIT })
  return found.items
    .filter((row) => row.kind === 'person' && row.email)
    .map((row) => ({ id: row.email ?? row.key, email: row.email ?? row.key, name: row.name }))
}

export function ReportingTree({
  show,
  from,
  focus,
  viewer,
  isAdmin,
  onFrom,
  onFocus,
  onFind,
}: {
  show: ReportingLinesShow
  from: string | undefined
  focus: string | undefined
  viewer: string | undefined
  isAdmin: boolean
  onFrom: (email: string | undefined) => void
  onFocus: (email: string | undefined) => void
  onFind: (email: string) => void
}) {
  const findId = useId()
  const includeAgents = show === 'agents'
  const wanted = focus ?? (from ? undefined : viewer)
  const base: LinesQuery = {
    root: from,
    depth: from ? 1 : 0,
    focus: wanted,
    includeAgents,
  }
  const first = useQuery({
    queryKey: linesKey(base),
    queryFn: () => firstAnswer(base, focus === undefined),
  })
  const [loadAll, setLoadAll] = useState<readonly string[]>([])
  const [rootPages, setRootPages] = useState(0)
  const [toggled, setToggled] = useState<Readonly<Record<string, boolean>>>({})
  const resetKey = JSON.stringify(base)
  const [seenKey, setSeenKey] = useState(resetKey)
  if (seenKey !== resetKey) {
    setSeenKey(resetKey)
    setLoadAll([])
    setRootPages(0)
    setToggled({})
  }
  const branches = useQueries({
    queries: loadAll.map((root) => {
      const query: LinesQuery = { root, depth: 1, includeAgents }
      return { queryKey: linesKey(query), queryFn: () => reportingLines(query) }
    }),
  })
  const pages = useQueries({
    queries: Array.from({ length: rootPages }, (_, index) => {
      const query: LinesQuery = {
        depth: 0,
        includeAgents,
        rootsOffset: (index + 1) * ROOTS_PAGE,
      }
      return { queryKey: linesKey(query), queryFn: () => reportingLines(query) }
    }),
  })
  const parts = useMemo(
    () =>
      [first, ...branches, ...pages].map((query) => ({
        answer: query.data,
        at: query.dataUpdatedAt,
      })),
    [first, branches, pages],
  )
  const tree = useMemo(() => mergeLines(parts), [parts])
  const loading = new Set(loadAll.filter((_, index) => branches[index]?.isPending))
  const failed = new Map(
    loadAll.flatMap((id, index) => {
      const branch = branches[index]
      return branch?.isError ? [[id, branch.error] as const] : []
    }),
  )
  const lastPage = pages[pages.length - 1]
  const isOpen = (id: string) => toggled[id] ?? linesOpenByDefault(tree, id)
  const request = (node: LinesNode) => {
    const index = loadAll.indexOf(node.id)
    if (index === -1) setLoadAll((prev) => (prev.includes(node.id) ? prev : [...prev, node.id]))
    else if (branches[index]?.isError) void branches[index]?.refetch()
  }
  const moreRoots = () => {
    if (lastPage?.isError) void lastPage.refetch()
    else setRootPages((count) => count + 1)
  }
  const toggle = (node: LinesNode, open: boolean) => {
    setToggled((prev) => ({ ...prev, [node.id]: open }))
    if (open && !node.children_included && (tree.children.get(node.id)?.length ?? 0) === 0)
      request(node)
  }
  const focusId = first.data?.focus_id ?? undefined
  const you = viewer ? personId(viewer) : undefined
  const path = new Set(linesChain(tree, focusId ?? you))
  useEffect(() => {
    if (!focus || !focusId) return
    const row = document.querySelector<HTMLElement>(`[data-lines-id="${CSS.escape(focusId)}"]`)
    row?.scrollIntoView({ block: 'center' })
    row?.focus({ preventScroll: true })
  }, [focus, focusId])
  const scrolled = useRef<string | undefined>(undefined)
  useEffect(() => {
    if (focus || !you || focusId !== you || scrolled.current === resetKey) return
    const row = document.querySelector<HTMLElement>(`[data-lines-id="${CSS.escape(you)}"]`)
    if (!row) return
    scrolled.current = resetKey
    const box = row.getBoundingClientRect()
    if (box.bottom > window.innerHeight) row.scrollIntoView({ block: 'center' })
  }, [focus, focusId, you, resetKey])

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
  const title = `From: ${startName ? linesName(startName) : 'the top'}`
  const anchor = focusId ? tree.nodes.get(focusId) : startName
  const correctionHref =
    anchor?.kind === 'person' && anchor.email ? personHref(anchor.email) : undefined
  const rootsTotal = from ? tree.roots.length : first.data.roots_total
  const rootsMissing = from ? 0 : Math.max(0, rootsTotal - tree.roots.length)

  return (
    <SectionCard
      id="reporting-lines"
      title={title}
      titleAs="h2"
      description={
        <>
          {first.data.viewerOutside &&
            'You are not in the directory yet, so the tree opens from the top. '}
          A card is a person; <b>Agent</b> marks an agent under the person who answers for it and{' '}
          <b>Agent-led</b> an agent that leads a unit. A collapsed card says how many sit under it;
          open it to load them. Arrow keys move through the tree and open or close a card. A line is
          wrong?{' '}
          {correctionHref ? (
            <AppLink href={correctionHref}>Report a correction</AppLink>
          ) : (
            'Open the person’s card and choose Report a correction'
          )}
          .
        </>
      }
      actions={
        <>
          {(from || focus) && (
            <Button
              variant="secondary"
              size="small"
              onClick={() => {
                onFocus(undefined)
                onFrom(undefined)
              }}
            >
              From the top
            </Button>
          )}
          <Button
            variant="secondary"
            size="small"
            onClick={() =>
              setToggled(
                Object.fromEntries(
                  [...tree.nodes.values()]
                    .filter((node) => node.children_count > 0 && !path.has(node.id))
                    .map((node) => [node.id, false]),
                ),
              )
            }
          >
            Collapse all
          </Button>
        </>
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
      <LinesTree
        tree={tree}
        isOpen={isOpen}
        onToggle={toggle}
        onLoadAll={request}
        loading={loading}
        failed={failed}
        path={path}
        you={you}
        active={focusId ?? (you && tree.nodes.has(you) ? you : undefined)}
        rootsTotal={rootsTotal}
        rootsMissing={rootsMissing}
        rootsLoading={Boolean(lastPage?.isPending)}
        rootsError={lastPage?.isError ? lastPage.error : undefined}
        onMoreRoots={moreRoots}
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
