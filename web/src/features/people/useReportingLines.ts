import { useQueries, useQuery } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import { linesKey, reportingLines, type LinesQuery } from './api'
import { linesChain, linesOpenByDefault, mergeLines, type LinesNode } from './model'

export const ROOTS_PAGE = 50

export function personId(email: string): string {
  return `person:${email.trim().toLowerCase()}`
}

export interface ReportingLinesArgs {
  includeAgents: boolean
  from: string | undefined
  focus: string | undefined
  viewer: string | undefined
  depth: number
}

export function useReportingLines({
  includeAgents,
  from,
  focus,
  viewer,
  depth,
}: ReportingLinesArgs) {
  const wanted = focus ?? (from ? undefined : viewer)
  const base: LinesQuery = { root: from, depth, focus: wanted, includeAgents }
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
  const isOpen = useCallback(
    (id: string) => toggled[id] ?? linesOpenByDefault(tree, id),
    [toggled, tree],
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
  const focusId = first.data?.focus_id ?? undefined
  const you = viewer ? personId(viewer) : undefined
  const path = useMemo(() => new Set(linesChain(tree, focusId ?? you)), [tree, focusId, you])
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
  }
}
