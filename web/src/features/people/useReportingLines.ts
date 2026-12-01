import { useQueries, useQuery } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import { linesKey, reportingLines, type LinesQuery } from './api'
import { linesChain, linesOpenByDefault, mergeLines, type LinesNode } from './model'

export const ROOTS_PAGE = 50
export const REVEAL_PAGE = 200

export function personId(email: string): string {
  return `person:${email.trim().toLowerCase()}`
}

export interface ReportingLinesArgs {
  includeAgents: boolean
  from: string | undefined
  focus: string | undefined
  viewer: string | undefined
  depth: number
  highlights?: readonly string[]
  accessGroups?: readonly string[]
  unit?: string
}

export function useReportingLines({
  includeAgents,
  from,
  focus,
  viewer,
  depth,
  highlights: asked,
  accessGroups,
  unit,
}: ReportingLinesArgs) {
  const highlights = (asked ?? []).filter((lens) => lens !== 'access_group' || accessGroups?.length)
  const incomplete = (asked ?? []).length > 0 && highlights.length === 0
  const scope = incomplete ? undefined : unit
  const lensOn = Boolean(highlights.length > 0 || scope)
  const wanted = focus ?? (from || lensOn ? undefined : viewer)
  const lens = {
    ...(highlights.length > 0 && { highlights }),
    ...(highlights.includes('access_group') && { accessGroups }),
    ...(scope && { unit: scope }),
  }
  const base: LinesQuery = {
    root: from,
    depth,
    focus: wanted,
    includeAgents,
    ...lens,
    ...(lensOn && { reveal: true }),
  }
  const first = useQuery({
    queryKey: linesKey(base),
    queryFn: () => reportingLines(base),
  })
  const [loadAll, setLoadAll] = useState<readonly string[]>([])
  const [rootPages, setRootPages] = useState(0)
  const [siblings, setSiblings] = useState<readonly string[]>([])
  const [full, setFull] = useState(false)
  const [expandLimit, setExpandLimit] = useState(0)
  const [toggled, setToggled] = useState<Readonly<Record<string, boolean>>>({})
  const [reveals, setReveals] = useState<readonly number[]>([])
  const resetKey = JSON.stringify(base)
  const [seenKey, setSeenKey] = useState(resetKey)
  if (seenKey !== resetKey) {
    setSeenKey(resetKey)
    setLoadAll([])
    setRootPages(0)
    setToggled({})
    setSiblings([])
    setFull(false)
    setExpandLimit(0)
    setReveals([])
  }
  const branches = useQueries({
    queries: loadAll.map((root) => {
      const query: LinesQuery = { root, depth: 1, includeAgents, ...lens }
      return { queryKey: linesKey(query), queryFn: () => reportingLines(query) }
    }),
  })
  const pages = useQueries({
    queries: Array.from({ length: rootPages }, (_, index) => {
      const query: LinesQuery = {
        depth: 0,
        includeAgents,
        rootsOffset: (index + 1) * ROOTS_PAGE,
        ...lens,
      }
      return { queryKey: linesKey(query), queryFn: () => reportingLines(query) }
    }),
  })
  const opened = useQueries({
    queries: reveals.map((offset) => {
      const query: LinesQuery = {
        root: from,
        depth: 0,
        includeAgents,
        ...lens,
        reveal: true,
        revealOffset: offset,
      }
      return { queryKey: linesKey(query), queryFn: () => reportingLines(query) }
    }),
  })
  const parts = useMemo(
    () =>
      [first, ...branches, ...pages, ...opened].map((query) => ({
        answer: query.data,
        at: query.dataUpdatedAt,
      })),
    [first, branches, pages, opened],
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
  const focusId = first.data?.focus_id ?? undefined
  const paths = useMemo(() => {
    if (!lensOn) return undefined
    const chains = [...tree.nodes.values()]
      .filter((node) => node.highlight_match)
      .map((node) => linesChain(tree, node.id))
    if (focusId) chains.push(linesChain(tree, focusId))
    return { chains, ancestors: new Set(chains.flatMap((chain) => chain.slice(0, -1))) }
  }, [lensOn, tree, focusId])
  const isOpen = useCallback(
    (id: string) => toggled[id] ?? (paths ? paths.ancestors.has(id) : linesOpenByDefault(tree, id)),
    [toggled, tree, paths],
  )
  const request = (node: Pick<LinesNode, 'id'>) => {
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
  const revealed =
    reveals.length > 0
      ? reveals[reveals.length - 1]! + (opened[opened.length - 1]?.data?.highlight_revealed ?? 0)
      : (first.data?.highlight_revealed ?? 0)
  const revealing = opened.some((query) => query.isPending)
  const failedReveal = opened.find((query) => query.isError)
  const retryReveal = () => void failedReveal?.refetch()
  const reveal = (offset: number) =>
    setReveals((prev) => (prev.includes(offset) ? prev : [...prev, offset]))
  const you = viewer ? personId(viewer) : undefined
  const path = useMemo(
    () => new Set(linesChain(tree, focusId ?? (lensOn ? undefined : you))),
    [tree, focusId, you, lensOn],
  )
  return {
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
    revealFailed: failedReveal !== undefined,
    retryReveal,
    highlightTotal: first.data?.highlight_total ?? 0,
  }
}
