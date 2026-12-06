import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouter, useRouterState } from '@tanstack/react-router'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useNarrow } from '../../patterns'
import { useDockShortcut } from '../../patterns/AgnesDock'
import {
  WORKFLOW_FRAME_READY_MESSAGE,
  WORKFLOW_PROPOSED_MESSAGE,
  WORKFLOW_WORKING_COPY_MESSAGE,
} from '../chat/workflowPropose'
import type { WorkflowsApi } from './api'
import {
  DOCK_CLOSED_ROOM,
  DesignerBubble,
  dockHeight,
  type DesignerAbout,
  type DesignerDock,
  type DesignerQuestion,
  type DesignerView,
} from './DesignerBubble'
import { WORKFLOW_RENAMED_MESSAGE, WORKFLOW_SAVED_MESSAGE } from './designer'
import { readDesignerView, saveDesignerView, useDesignerDock, useRoomWidth } from './designerDock'
import { pageAbout, pageTab } from './designerPage'
import { ALL_OF, DEFINITION_KEY, LIST_KEY, READINESS_ALL, RUN_KEY, SHOW_KEY } from './keys'
import { positiveInteger } from './readiness'
import type { WorkflowShow } from './types'
import { useRuns } from './useRuns'

export interface DesignerRequest {
  text: string | null
  send?: boolean
}

export interface DesignerSurface {
  onMessage: (message: Record<string, unknown>, source: MessageEventSource | null) => void
  about?: DesignerAbout | null
  onAboutCleared?: () => void
  ready?: boolean
}

interface DesignerShared {
  view: DesignerView
  beside: boolean
  setSurface: (surface: DesignerSurface | null) => void
  setShownVersion: (version: number | null) => void
}

const DesignerContext = createContext<DesignerShared | null>(null)
const DESIGNER_ROOM_VAR = '--floating-bar-room'
const DesignerCoverContext = createContext<((width: number) => void) | null>(null)

export function useDesignerCover(width: number): void {
  const setCovered = useContext(DesignerCoverContext)
  useEffect(() => {
    if (!setCovered) return
    setCovered(width)
    return () => setCovered(0)
  }, [setCovered, width])
}

export function useDesignerView(): DesignerView {
  return useContext(DesignerContext)?.view ?? 'closed'
}

export function useDesignerBeside(): boolean {
  return useContext(DesignerContext)?.beside ?? false
}

export function useDesignerVersion(version: number | null): void {
  const setShownVersion = useContext(DesignerContext)?.setShownVersion
  useEffect(() => {
    if (!setShownVersion) return
    setShownVersion(version)
    return () => setShownVersion(null)
  }, [setShownVersion, version])
}

export function useDesignerSurface(surface: DesignerSurface | null): void {
  const setSurface = useContext(DesignerContext)?.setSurface
  useEffect(() => {
    if (!setSurface) return
    setSurface(surface)
  }, [setSurface, surface])
  useEffect(() => {
    if (!setSurface) return
    return () => setSurface(null)
  }, [setSurface])
}

function useColumnDock(): [(element: HTMLElement | null) => () => void, DesignerDock | null] {
  const [dock, setDock] = useState<DesignerDock | null>(null)
  const ref = useCallback((element: HTMLElement | null) => {
    if (!element) return () => undefined
    const measure = () => {
      const rect = element.getBoundingClientRect()
      const next = {
        left: Math.round(rect.left),
        right: Math.round(window.innerWidth - rect.right),
      }
      setDock((prev) =>
        prev && prev.left === next.left && prev.right === next.right ? prev : next,
      )
    }
    measure()
    const watch = new ResizeObserver(measure)
    watch.observe(element)
    window.addEventListener('resize', measure)
    return () => {
      watch.disconnect()
      window.removeEventListener('resize', measure)
    }
  }, [])
  return [ref, dock]
}

export function WorkflowDesigner({
  show,
  client,
  designable,
  request,
  onRequestTaken,
  children,
}: {
  show: WorkflowShow
  client: WorkflowsApi
  designable: boolean
  request: DesignerRequest | null
  onRequestTaken: () => void
  children: ReactNode
}) {
  const id = show.artifact_id
  const narrow = useNarrow()
  const router = useRouter()
  const queryClient = useQueryClient()
  const search = useRouterState({ select: (state) => state.location.search }) as Record<
    string,
    unknown
  >
  const tab = pageTab(search.tab)
  const runId =
    tab === 'runs' && typeof search.run === 'string' && search.run !== '' ? search.run : null
  const version = positiveInteger(String(search.version ?? ''))
  const head = show.versions[0]?.version_number ?? show.version?.version_number ?? null
  const [shownVersion, setShownVersion] = useState<number | null>(null)

  const [designer, setDesigner] = useState<{
    view: DesignerView
    ask: DesignerQuestion | null
    firstAsk: string | null
  }>(() => ({
    // A designer left open reopens; one only hidden stays unloaded until asked
    // for, so a hidden chat frame never loads on every visit.
    view: designable && readDesignerView(id) === 'open' ? 'open' : 'closed',
    ask: null,
    firstAsk: null,
  }))
  useEffect(() => {
    if (designable) saveDesignerView(id, designer.view)
  }, [designable, id, designer.view])
  const openDesigner = useCallback(
    (text: string | null) =>
      setDesigner((prev) => ({
        ...prev,
        view: 'open',
        ask: text ? { text, seq: (prev.ask?.seq ?? 0) + 1 } : prev.ask,
      })),
    [],
  )
  const dropFirstAsk = useCallback(
    () => setDesigner((prev) => (prev.firstAsk === null ? prev : { ...prev, firstAsk: null })),
    [],
  )
  useEffect(() => {
    if (!request) return
    onRequestTaken()
    if (!designable) return
    const { text, send } = request
    if (send && text) setDesigner((prev) => ({ ...prev, view: 'open', firstAsk: text }))
    else openDesigner(text)
  }, [request, designable, onRequestTaken, openDesigner])
  const minimize = useCallback(() => setDesigner((prev) => ({ ...prev, view: 'minimized' })), [])
  useDockShortcut(designable, () => (designer.view === 'open' ? minimize() : openDesigner(null)))

  const [surface, setSurface] = useState<DesignerSurface | null>(null)
  const awake = designable && designer.view !== 'closed'

  const loaded = head !== null && show.version?.version_number === head
  const headDefinition = useQuery({
    queryKey: DEFINITION_KEY(id, head),
    queryFn: async () => (await client.show(id, head ?? undefined)).version ?? null,
    enabled: awake && surface === null && head !== null && !loaded,
    retry: false,
  })
  const headYaml = loaded ? (show.version?.yaml ?? null) : (headDefinition.data?.yaml ?? null)
  const run = useQuery({
    queryKey: RUN_KEY(id, runId ?? ''),
    queryFn: () => client.run(runId ?? ''),
    enabled: awake && runId !== null,
    retry: false,
  })
  const runs = useRuns(client, id, awake && tab === 'runs' && runId === null)
  const page = useMemo(
    () =>
      designable
        ? pageAbout({
            tab,
            runId,
            run: run.data,
            runs: runs.data?.rows,
            version,
            head,
            shownVersion,
          })
        : null,
    [designable, tab, runId, run.data, runs.data, version, head, shownVersion],
  )
  const [cleared, setCleared] = useState<string | null>(null)
  useEffect(() => {
    if (cleared !== null && page?.about.name !== cleared) setCleared(null)
  }, [cleared, page])
  const shown = page && page.about.name !== cleared ? page : null

  const copy = useMemo(
    () =>
      head !== null && headYaml
        ? {
            type: WORKFLOW_WORKING_COPY_MESSAGE,
            artifactId: id,
            baseVersion: head,
            yaml: headYaml,
            ...(shown ? { page: shown.context } : {}),
          }
        : null,
    [id, head, headYaml, shown],
  )
  const frame = useRef<Window | null>(null)
  const copyRef = useRef(copy)
  copyRef.current = copy
  const surfaceRef = useRef(surface)
  surfaceRef.current = surface
  const pending = useRef<Record<string, unknown> | null>(null)

  const hasSurface = surface !== null
  useEffect(() => {
    const target = surfaceRef.current
    if (!frame.current) return
    if (target)
      target.onMessage({ type: WORKFLOW_FRAME_READY_MESSAGE, artifactId: id }, frame.current)
    else if (copyRef.current) frame.current.postMessage(copyRef.current, window.location.origin)
  }, [hasSurface, id])
  useEffect(() => {
    if (!copy || surfaceRef.current) return
    frame.current?.postMessage(copy, window.location.origin)
  }, [copy])
  const ready = surface?.ready === true
  useEffect(() => {
    const target = surfaceRef.current
    const proposal = pending.current
    if (!ready || !target || !proposal) return
    pending.current = null
    target.onMessage(proposal, frame.current)
  }, [ready])

  const refresh = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: SHOW_KEY(id) })
    void queryClient.invalidateQueries({ queryKey: [...ALL_OF(id), 'version'] })
    void queryClient.invalidateQueries({ queryKey: READINESS_ALL(id) })
    void queryClient.invalidateQueries({ queryKey: LIST_KEY })
  }, [queryClient, id])
  const onMessage = useCallback(
    (message: Record<string, unknown>, source: MessageEventSource | null) => {
      if (message.artifactId !== id) return
      if (message.type === WORKFLOW_FRAME_READY_MESSAGE && source && 'postMessage' in source)
        frame.current = source as Window
      if (message.type === WORKFLOW_RENAMED_MESSAGE) {
        void queryClient.invalidateQueries({ queryKey: SHOW_KEY(id) })
        void queryClient.invalidateQueries({ queryKey: LIST_KEY })
        return
      }
      const target = surfaceRef.current
      if (target) {
        target.onMessage(message, source)
        return
      }
      if (message.type === WORKFLOW_FRAME_READY_MESSAGE) {
        if (copyRef.current) frame.current?.postMessage(copyRef.current, window.location.origin)
        return
      }
      if (message.type === WORKFLOW_SAVED_MESSAGE) {
        refresh()
        return
      }
      if (message.type === WORKFLOW_PROPOSED_MESSAGE) {
        pending.current = message
        const { pathname, searchStr } = router.state.location
        const params = new URLSearchParams(searchStr)
        params.delete('tab')
        params.delete('run')
        params.delete('version')
        const rest = params.toString()
        void router.navigate({ href: rest ? `${pathname}?${rest}` : pathname })
      }
    },
    [id, refresh, router, queryClient],
  )

  const [roomRef, room] = useRoomWidth()
  const [columnRef, dock] = useColumnDock()
  const [covered, setCovered] = useState(0)
  const clearOfPanel = useMemo(
    () => (dock && covered > 0 ? { left: dock.left, right: dock.right + covered } : dock),
    [dock, covered],
  )
  const attach = useCallback(
    (element: HTMLDivElement | null) => {
      const unroom = roomRef(element)
      const uncolumn = columnRef(element)
      return () => {
        unroom()
        uncolumn()
      }
    },
    [roomRef, columnRef],
  )
  const [layout, setLayout] = useDesignerDock(room)
  const docked = designable && !narrow && dock !== null
  const sideOpen = docked && layout.placement === 'right' && designer.view === 'open'
  const shared = useMemo(
    () => ({ view: designer.view, beside: sideOpen, setSurface, setShownVersion }),
    [designer.view, sideOpen],
  )
  const dockRoom =
    designer.view !== 'open'
      ? DOCK_CLOSED_ROOM
      : layout.placement === 'float'
        ? '0px'
        : dockHeight(layout)
  const reserveDockRoom = useCallback(
    (element: HTMLDivElement | null) => element?.style.setProperty('height', dockRoom),
    [dockRoom],
  )
  const reserving = (docked && !sideOpen) || (designable && narrow && designer.view !== 'open')
  useEffect(() => {
    if (!reserving) return
    const root = document.documentElement
    root.style.setProperty(DESIGNER_ROOM_VAR, dockRoom)
    return () => {
      root.style.removeProperty(DESIGNER_ROOM_VAR)
    }
  }, [reserving, dockRoom])
  const about = surface?.about ?? shown?.about ?? null
  const surfaceCleared = surface?.onAboutCleared
  const pageName = page?.about.name ?? null
  const onAboutCleared = useCallback(() => {
    if (surfaceCleared) surfaceCleared()
    else setCleared(pageName)
  }, [surfaceCleared, pageName])

  return (
    <DesignerContext.Provider value={shared}>
      <div
        ref={attach}
        className={sideOpen ? 'tw:flex tw:items-start tw:gap-4' : 'tw:flex tw:flex-col'}
      >
        <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col">
          <DesignerCoverContext.Provider value={setCovered}>
            {children}
          </DesignerCoverContext.Provider>
          {reserving ? <div ref={reserveDockRoom} aria-hidden className="tw:shrink-0" /> : null}
        </div>
        {designable ? (
          <DesignerBubble
            artifactId={id}
            view={designer.view}
            ask={designer.ask}
            firstAsk={designer.firstAsk}
            onFirstAskDropped={dropFirstAsk}
            onOpen={(text) => openDesigner(text ?? null)}
            onMinimize={minimize}
            onMessage={onMessage}
            dock={docked ? clearOfPanel : null}
            layout={layout}
            onLayout={setLayout}
            about={about}
            onAboutCleared={onAboutCleared}
            workflowName={show.title ?? null}
          />
        ) : null}
      </div>
    </DesignerContext.Provider>
  )
}
