import { Button } from '@keboola/design'
import { useQueries, useQuery } from '@tanstack/react-query'
import { useEffect, useId, useMemo, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { AppLink, StateView } from '../../patterns'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { SectionCard } from '../../patterns/SectionCard'
import { linesKey, peopleApi, reportingLines, type LinesQuery } from './api'
import { LinesTree } from './LinesTree'
import {
  linesChain,
  linesOpenByDefault,
  mergeLines,
  personHref,
  type LinesAnswer,
  type LinesNode,
} from './model'

export type ReportingLinesShow = 'people' | 'agents'

const FIND_LIMIT = 8

function personId(email: string): string {
  return `person:${email.trim().toLowerCase()}`
}

function notFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

async function firstAnswer(query: LinesQuery, implicitFocus: boolean): Promise<LinesAnswer> {
  try {
    return await reportingLines(query)
  } catch (error) {
    if (implicitFocus && notFound(error)) return reportingLines({ ...query, focus: undefined })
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
  onFrom,
  onFocus,
}: {
  show: ReportingLinesShow
  from: string | undefined
  focus: string | undefined
  viewer: string | undefined
  onFrom: (email: string | undefined) => void
  onFocus: (email: string | undefined) => void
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
  const [toggled, setToggled] = useState<Readonly<Record<string, boolean>>>({})
  const resetKey = JSON.stringify(base)
  const [seenKey, setSeenKey] = useState(resetKey)
  if (seenKey !== resetKey) {
    setSeenKey(resetKey)
    setLoadAll([])
    setToggled({})
  }
  const branches = useQueries({
    queries: loadAll.map((root) => {
      const query: LinesQuery = { root, depth: 1, includeAgents }
      return { queryKey: linesKey(query), queryFn: () => reportingLines(query) }
    }),
  })
  const answers = useMemo(
    () => [first.data, ...branches.map((branch) => branch.data)],
    [first.data, branches],
  )
  const tree = useMemo(() => mergeLines(answers), [answers])
  const loading = new Set(loadAll.filter((_, index) => branches[index]?.isPending))
  const failed = new Set(loadAll.filter((_, index) => branches[index]?.isError))
  const isOpen = (id: string) => toggled[id] ?? linesOpenByDefault(tree, id)
  const request = (node: LinesNode) => {
    setLoadAll((prev) => {
      if (!prev.includes(node.id)) return [...prev, node.id]
      const index = prev.indexOf(node.id)
      if (branches[index]?.isError) void branches[index]?.refetch()
      return prev
    })
  }
  const toggle = (node: LinesNode, open: boolean) => {
    setToggled((prev) => ({ ...prev, [node.id]: open }))
    if (open && !node.children_included && (tree.children.get(node.id)?.length ?? 0) === 0)
      request(node)
  }
  const focusId = first.data?.focus_id ?? undefined
  const highlighted = new Set(
    [focusId, viewer ? personId(viewer) : undefined].filter((id): id is string => Boolean(id)),
  )
  useEffect(() => {
    if (!focus || !focusId) return
    const row = document.querySelector<HTMLElement>(`[data-lines-id="${CSS.escape(focusId)}"]`)
    row?.scrollIntoView({ block: 'center' })
    row?.focus({ preventScroll: true })
  }, [focus, focusId])

  if (first.isPending) return <StateView state="loading" message="Loading reporting lines" />
  if (first.isError)
    return notFound(first.error) && focus ? (
      <StateView
        state="nothing_found"
        message={`${focus} is not in the reporting lines. Open their card from People, or start from the top.`}
        action={<Button onClick={() => onFocus(undefined)}>From the top</Button>}
      />
    ) : (
      <StateView
        state="failed"
        message={`The reporting lines could not be loaded. ${humanError(first.error)}`}
        action={<Button onClick={() => void first.refetch()}>Try again</Button>}
      />
    )
  if (tree.roots.length === 0)
    return (
      <StateView
        state="empty"
        size="page"
        title="Nobody is in the directory yet"
        message="An admin imports an HR export; reporting lines follow each person's manager."
      />
    )

  const start = from ? tree.nodes.get(personId(from)) : undefined
  const top = tree.roots.length === 1 ? tree.nodes.get(tree.roots[0] ?? '') : undefined
  const title = start ? `From: ${start.name}` : `From: ${top?.name ?? 'the top'}`
  const anchor = focusId ? tree.nodes.get(focusId) : (start ?? top)
  const correctionHref =
    anchor?.kind === 'person' && anchor.email ? personHref(anchor.email) : undefined
  const chain = linesChain(tree, focusId)

  return (
    <SectionCard
      id="reporting-lines"
      title={title}
      titleAs="h2"
      description={
        <>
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
                    .filter((node) => node.children_count > 0 && !chain.includes(node.id))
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
        aria-label="Find someone in the reporting lines"
        placeholder="Find someone in the reporting lines"
        onChange={(person) => {
          if (!person) return
          onFrom(undefined)
          onFocus(person.email)
        }}
      />
      <LinesTree
        tree={tree}
        isOpen={isOpen}
        onToggle={toggle}
        onLoadAll={request}
        loading={loading}
        failed={failed}
        highlighted={highlighted}
        you={viewer ? personId(viewer) : undefined}
      />
    </SectionCard>
  )
}
