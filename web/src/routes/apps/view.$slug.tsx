import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { AppLink, ViewerPage } from '../../patterns'
import { toast } from '../../patterns/toast'
import { humanError } from '../../api/errorMessages'
import { KindTile } from '../../patterns/KindTile'
import { StateView } from '../../patterns/StateView'
import { StatusMark } from '../../patterns/StatusMark'
import { canOpenApp } from '../../features/artifacts-filters/appRows'
import { agentViewsSwitchedOff, dataAppDetailApi } from '../../features/data-app-detail/api'
import { AGENT_ACCESS_QUERY_KEY, DETAIL_QUERY_KEY } from '../../features/data-app-detail/keys'
import { startLastWorking } from '../../features/data-app-detail/lastWorking'
import { appState, linkedBadge } from '../../features/data-app-detail/present'
import {
  AppSettingsSheet,
  isAppSheetSection,
  type AppSheetSection,
} from '../../features/data-app-detail/AppSettingsSheet'
import { useDataAppHeaderActions } from '../../features/data-app-detail/headerActions'
import {
  AppOperations,
  isAppOpsTab,
  type AppOpsTab,
} from '../../features/data-app-detail/AppOperations'
import { AppCanvas, LoadFailed } from '../../features/data-app-view/AppCanvas'
import { AccessChip } from '../../features/data-app-view/AccessChip'
import { accessChip } from '../../features/data-app-view/accessSummary'
import { ownerLabel, unavailableView } from '../../features/data-app-view/unavailable'
import { UnavailableState } from '../../features/data-app-view/UnavailableState'
import { useAnswering, useFrameGrace } from '../../features/data-app-view/useAnswering'
import { openEngineSetup } from '../../features/chat/errorCopy'
import { AskAppBar } from '../../features/data-app-view/AskAppBar'
import { CommandConfirmBar } from '../../features/data-app-view/CommandConfirmBar'
import { useAppUiCommands } from '../../features/data-app-view/useAppUiCommands'
import { AskSheet, NEEDS } from '../../features/data-app-view/AskSheet'
import {
  DEFAULT_SHARE,
  MAX_SHARE,
  MIN_SHARE,
  readLegacyAskMode,
  readShare,
  saveShare,
} from '../../features/data-app-view/askDockPrefs'
import {
  dockEscape,
  DockLauncher,
  DockSeam,
  DockWindow,
  useDockShortcut,
} from '../../patterns/AgnesDock'
import {
  DOCK_MIN_WIDTH,
  useDockLayout,
  useRoomWidth,
  type DockPlacement,
  type DockSurface,
} from '../../patterns/agnesDockLayout'
import {
  askChatList,
  hasOlderAskChats,
  type AskChat,
} from '../../features/data-app-view/askHistory'
import { chatApi } from '../../features/chat/api'
import { chatsApi } from '../../features/chats/api'
import {
  askPlaceholder,
  appAskContext,
  askAvailability,
  askedTab,
  starterQuestions,
  canTypeAnswer,
  typedAnswer,
  waitingOn,
} from '../../features/data-app-view/askModel'
import { lastUserText } from '../../features/chat/transcriptReducer'
import {
  ROOT_TAB,
  FRAME_ARRIVAL_WAIT_MS,
  FRAME_MENU_TYPE,
  FRAME_NAVIGATE_WAIT_MS,
  FRAME_THEME_TYPE,
  agnesSearch,
  locationFromFrame,
  locationLabel,
  passKey,
  passParams,
  withPass,
  type FrameLocation,
  frameAskAllowed,
  askFromFrame,
  currentScheme,
  frameNavigates,
  frameOrigin,
  frameTarget,
  isIsolatedOrigin,
  isReadyFromFrame,
  navigateMessage,
  pinnableTabs,
  tabsOf,
} from '../../features/data-app-view/model'
import { useAppAsk } from '../../features/data-app-view/useAppAsk'
import { FlagBar } from '../../features/data-app-view/FlagBar'
import { TrustBar, TrustStop } from '../../features/data-app-view/TrustNotice'
import { trustBlockKind, trustView } from '../../features/data-app-view/trustModel'
import { trustCovers, trustPeriod, useAppTrust } from '../../features/data-app-view/useAppTrust'
import { PageFlags, usePageFlagCount } from '../../features/data-app-view/PageFlags'
import { usePageKnown } from '../../features/data-app-view/usePageKnown'
import { usePreviewGrant } from '../../features/data-app-view/usePreviewGrant'
import { usePinMenu } from '../../features/nav-pins/usePinMenu'
import { sectionOf, sectionTabIds } from '../../features/app-menu/model'
import { useAppMenu } from '../../features/app-menu/useAppMenu'
import { pageSwitchItems } from '../../features/data-app-view/pageSwitcher'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { brandNames } from '../../brand'
import { useNarrow, type ComposerHandle } from '../../patterns'
import { useValidatedSearch } from '../../useValidatedSearch'

interface ViewSearch {
  tab?: string
  chat?: string
  settings?: AppSheetSection
  ops?: AppOpsTab
  /** Plain extra parameters (such as `entity` or `period`), kept flat and handed to the app page the tab opens. */
  [key: string]: string | undefined
}

const FLAG_ID = /^[A-Za-z0-9_-]{1,64}$/
const ASK_MAX = 600

export const Route = createFileRoute('/apps/view/$slug')({
  validateSearch: (raw: Record<string, unknown>): ViewSearch => ({
    ...(typeof raw.tab === 'string' && raw.tab ? { tab: raw.tab.slice(0, 128) } : {}),
    ...(typeof raw.chat === 'string' && raw.chat ? { chat: raw.chat.slice(0, 128) } : {}),
    ...(isAppSheetSection(raw.settings) ? { settings: raw.settings } : {}),
    ...(isAppOpsTab(raw.ops) ? { ops: raw.ops } : {}),
    ...(typeof raw.ask === 'string' && raw.ask.trim()
      ? { ask: raw.ask.trim().slice(0, ASK_MAX) }
      : {}),
    // The flag that brought you here, for the bar above the app (never handed to the app).
    ...(typeof raw.flag === 'string' && FLAG_ID.test(raw.flag) ? { flag: raw.flag } : {}),
    ...passParams(raw),
  }),
  remountDeps: ({ params }) => params.slug,
  component: DataAppViewRoute,
})

const ASK_PANEL = 'agnes'
const WAITING_SHARE = 65
const APP_DOCK: DockSurface = {
  key: 'apps',
  defaultPlacement: 'bottom',
  hostMinWidth: 960,
  legacyPlacement: () => (readLegacyAskMode() === 'float' ? 'float' : null),
}
const RIGHT_TOO_NARROW = 'Needs a wider window, or the app gets too narrow to read'

const ASK_LEAVE_COPY = {
  title: 'Leave without sending your question?',
  body: 'The question you typed will be lost.',
  confirmLabel: 'Leave',
}

const NOT_SERVED_STATES = new Set(['stopped', 'failed', 'error'])
const WAKING_STATES = new Set(['sleeping', 'deploying'])
const WAKING_POLL_MS = 3000
const WAKING_POLL_FOR_MS = 450_000

function canvasWindow(): Window | null {
  return (
    document.querySelector<HTMLIFrameElement>('.viewer-page__canvas iframe')?.contentWindow ?? null
  )
}

function DataAppViewRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = dataAppDetailApi(api)
  const on = bootstrap.switches?.data_app_viewer === true
  const agentAccessOn = bootstrap.switches?.agent_data_app_access === true
  const search = useValidatedSearch(Route)
  const pinsOn = agentAccessOn
  const brand = brandNames(bootstrap.instance).short
  const canChat = agentAccessOn && bootstrap.user.can_chat === true
  const [panel, setPanel] = useState<string | null>(null)
  const wakingSince = useRef<number | null>(null)

  const query = useQuery({
    queryKey: DETAIL_QUERY_KEY(slug),
    queryFn: () => (on ? client.get(slug) : Promise.reject(new ApiError('Not found', 404, []))),
    retry: on ? 1 : false,
    refetchInterval: (q) => {
      if (!WAKING_STATES.has(q.state.data?.state ?? '')) {
        wakingSince.current = null
        return false
      }
      wakingSince.current ??= Date.now()
      return Date.now() - wakingSince.current < WAKING_POLL_FOR_MS ? WAKING_POLL_MS : false
    },
  })
  const app = query.data
  const servable =
    app !== undefined &&
    app.kind === 'hosted' &&
    !app.is_draft &&
    !app.trashed_at &&
    (canOpenApp(app) || (app.my_role === 'owner' && Boolean(app.url)))
  const running = servable && !NOT_SERVED_STATES.has(app.state ?? '')

  const access = useQuery({
    queryKey: AGENT_ACCESS_QUERY_KEY(slug),
    queryFn: () => client.agentAccess(slug),
    enabled: running && agentAccessOn,
    retry: false,
  })

  const [attempt, setAttempt] = useState(0)
  const silent = useAnswering(client, slug, running && app?.state === 'running')
  const [frameLoadStart, setFrameLoadStart] = useState<number | null>(null)
  const answering = useFrameGrace(frameLoadStart, silent.recheck) ? null : silent.answering
  const needsGrant = running && !!app && !isIsolatedOrigin(app.url) && app.my_role === 'owner'
  const grant = usePreviewGrant(api, slug, needsGrant, attempt)

  const urlPass = passParams(search)
  const urlPassKey = passKey(urlPass)
  const urlPassRef = useRef(urlPass)
  urlPassRef.current = urlPass
  const sheetHref = (section: AppSheetSection) => {
    const params = new URLSearchParams()
    if (search.tab) params.set('tab', search.tab)
    if (search.chat) params.set('chat', search.chat)
    Object.entries(urlPass ?? {}).forEach(([key, value]) => params.set(key, value))
    params.set('settings', section)
    return `/apps/view/${encodeURIComponent(slug)}?${params.toString()}`
  }
  const pageHref = `/apps/detail/${encodeURIComponent(slug)}`
  const notFound = <StateView size="page" state="not_found" message="This app no longer exists." />

  const menu = useAppMenu(pinsOn && running, false)
  const menuSection = sectionOf(menu.data?.sections, slug)
  const menuShown = menuSection !== null && menuSection.items.length > 0
  const menuTabs = menuSection
    ? [...menuSection.items, ...(menuSection.more ?? [])].map((item) => ({
        id: item.tab_id,
        label: item.label,
        path: item.path,
      }))
    : undefined
  const declared = tabsOf(
    access.data?.tabs && access.data.tabs.length > 0 ? access.data.tabs : menuTabs,
    app?.name ?? 'App',
  )
  const startTab = search.tab ? null : (declared.find((tab) => tab.id !== ROOT_TAB) ?? null)
  const activeTab = declared.find((tab) => tab.id === search.tab && tab.id !== ROOT_TAB) ?? startTab
  const waitingForTabs = running && agentAccessOn && access.isPending
  const rootOnly = useRef(false)
  rootOnly.current = declared.length === 0 && !waitingForTabs
  const requestedTab = useRef(search.tab)
  requestedTab.current = search.tab
  const passFor = useRef((tab: string | null) =>
    tab === null && requestedTab.current && !rootOnly.current ? undefined : urlPassRef.current,
  )
  const navigate = Route.useNavigate()
  const startTabId = startTab?.id ?? null
  useEffect(() => {
    if (startTabId)
      void navigate({ search: (prev) => ({ ...prev, tab: startTabId }), replace: true })
  }, [startTabId, navigate])
  const menuShownRef = useRef(menuShown)
  const [location, setLocation] = useState<FrameLocation | null>(null)
  const reportedTab = useRef<string | null>(null)
  const activeTabId = activeTab?.id ?? null
  const [frameTabId, setFrameTabId] = useState<string | null>(activeTabId)
  const [frameVisit, setFrameVisit] = useState(0)
  const [framePass, setFramePass] = useState(
    search.tab && activeTabId === null ? undefined : urlPass,
  )
  const seenPass = useRef({ tab: activeTabId, key: urlPassKey })
  const mirrored = useRef(new Set<string>())
  const frameTabRef = useRef(activeTabId)
  const frameShows = useRef<string | null>(activeTabId)
  const navigatesInPlace = useRef(false)
  const arriving = useRef<string | null>(null)
  const arrivalTimer = useRef<number | undefined>(undefined)
  const tabPaths = useRef<ReadonlyMap<string, string>>(new Map())
  tabPaths.current = new Map(declared.map((tab) => [tab.id, tab.path]))
  const frameTargetOrigin = useRef<string | null>(null)
  frameTargetOrigin.current =
    app?.url !== undefined ? frameOrigin(app.url, window.location.origin) : null
  useEffect(() => {
    if (activeTabId !== null && activeTabId === reportedTab.current) {
      reportedTab.current = null
      return
    }
    reportedTab.current = null
    setLocation(null)
    window.clearTimeout(arrivalTimer.current)
    const reload = (tab: string | null) => {
      navigatesInPlace.current = false
      arriving.current = tab
      arrivalTimer.current = window.setTimeout(() => {
        arriving.current = null
      }, FRAME_ARRIVAL_WAIT_MS)
      if (frameTabRef.current === tab && frameShows.current !== tab)
        setFrameVisit((visit) => visit + 1)
      frameTabRef.current = tab
      frameShows.current = tab
      setFramePass(passFor.current(tab))
      setFrameTabId(tab)
    }
    const declaredPath = activeTabId === null ? undefined : tabPaths.current.get(activeTabId)
    const path = declaredPath === undefined ? undefined : withPass(declaredPath, urlPassRef.current)
    const frame = canvasWindow()
    const origin = frameTargetOrigin.current
    if (
      activeTabId !== null &&
      path !== undefined &&
      navigatesInPlace.current &&
      frameShows.current !== activeTabId &&
      frame !== null &&
      origin !== null
    ) {
      const tab = activeTabId
      arriving.current = tab
      frame.postMessage(navigateMessage(tab, path), origin)
      arrivalTimer.current = window.setTimeout(() => {
        if (frameShows.current !== tab) reload(tab)
      }, FRAME_NAVIGATE_WAIT_MS)
      return
    }
    reload(activeTabId)
  }, [activeTabId])
  useEffect(() => () => window.clearTimeout(arrivalTimer.current), [])
  useEffect(() => {
    const before = seenPass.current
    seenPass.current = { tab: activeTabId, key: urlPassKey }
    const own = mirrored.current.delete(`${activeTabId ?? ''}|${urlPassKey}`)
    if (own || before.tab !== activeTabId || before.key === urlPassKey) return
    if (activeTabId === null && !rootOnly.current) return
    mirrored.current.clear()
    const tab = activeTabId
    const pass = urlPassRef.current
    window.clearTimeout(arrivalTimer.current)
    setLocation(null)
    const reopen = () => {
      arriving.current = null
      navigatesInPlace.current = false
      frameTabRef.current = tab
      frameShows.current = tab
      setFrameTabId(tab)
      setFramePass(pass)
      setFrameVisit((visit) => visit + 1)
    }
    const declaredPath = tab === null ? undefined : tabPaths.current.get(tab)
    const frame = canvasWindow()
    const origin = frameTargetOrigin.current
    if (
      navigatesInPlace.current &&
      tab !== null &&
      declaredPath !== undefined &&
      frameShows.current === tab &&
      frame !== null &&
      origin !== null
    ) {
      arriving.current = tab
      frame.postMessage(navigateMessage(tab, withPass(declaredPath, pass)), origin)
      arrivalTimer.current = window.setTimeout(() => {
        if (arriving.current === tab) reopen()
      }, FRAME_NAVIGATE_WAIT_MS)
      return
    }
    reopen()
  }, [activeTabId, urlPassKey])
  const opsOpen = search.ops !== undefined
  useEffect(() => {
    if (!opsOpen) return
    window.clearTimeout(arrivalTimer.current)
    arriving.current = null
    navigatesInPlace.current = false
    frameTabRef.current = activeTabId
    frameShows.current = activeTabId
    setFramePass(passFor.current(activeTabId))
    setFrameTabId(activeTabId)
  }, [opsOpen, activeTabId])
  const frameTab = declared.find((tab) => tab.id === frameTabId && tab.id !== ROOT_TAB) ?? activeTab
  const knownTabs = useRef<ReadonlySet<string>>(new Set())
  knownTabs.current = new Set(declared.filter((tab) => tab.id !== ROOT_TAB).map((tab) => tab.id))
  const currentTab = useRef(activeTabId)
  currentTab.current = activeTabId
  const pageTitle = activeTab ? (location?.title ?? activeTab.label) : null
  const inMenu = new Set(menuShown ? sectionTabIds(menuSection) : [])
  const pageItems = menuShown ? [] : pageSwitchItems(slug, declared, inMenu, activeTabId)
  const appName = app?.name
  useEffect(() => {
    if (appName)
      document.title = `${pageTitle ? `${pageTitle} — ` : ''}${appName} — ${bootstrap.instance.name}`
  }, [appName, pageTitle, bootstrap.instance.name])
  const appParams = new URLSearchParams()
  if (search.tab) appParams.set('tab', search.tab)
  if (search.chat) appParams.set('chat', search.chat)
  Object.entries(urlPass ?? {}).forEach(([key, value]) => appParams.set(key, value))
  const appQuery = appParams.toString()
  const appHref = `/apps/view/${encodeURIComponent(slug)}${appQuery ? `?${appQuery}` : ''}`
  const setOps = (tab: AppOpsTab) =>
    void navigate({
      search: (prev) => ({ ...prev, settings: undefined, ops: tab }),
      replace: search.ops !== undefined,
    })
  const setSheet = (section: AppSheetSection | null) =>
    void navigate({
      search: (prev) => ({ ...prev, settings: section ?? undefined }),
      replace: search.settings !== undefined,
    })
  const pinItems = usePinMenu({
    enabled: pinsOn && running,
    slug,
    appName: app?.name ?? slug,
    tabs: pinnableTabs(declared.filter((tab) => !inMenu.has(tab.id))),
    listed: menuShown
      ? {
          label: menuSection.label,
          tabs: declared.filter((tab) => inMenu.has(tab.id)),
        }
      : null,
  })

  const activeAskTab = activeTab
    ? { ...activeTab, label: locationLabel(activeTab.label, location) }
    : (declared[0] ?? null)
  const page = usePageKnown(`${slug}:${activeTab?.id ?? ''}:${attempt}`, running)
  const pageTab = askedTab(activeAskTab, page.known)
  const askContext = appAskContext(slug, app?.name ?? slug, pageTab)
  const ask = useAppAsk({
    api,
    brand,
    viewerEmail: bootstrap.user.email ?? undefined,
    slug,
    appName: app?.name ?? slug,
    tab: pageTab,
  })
  const canAsk = canChat && !agentViewsSwitchedOff(access.error)
  const askWaitingOn = waitingOn(Object.values(ask.session.state.decisions))
  const askTypeable = canTypeAnswer(Object.values(ask.session.state.decisions))
  const askAgainText = lastUserText(ask.session.state).at(-1)?.trim() || null
  const askWaiting = Object.values(ask.session.state.decisions).some(
    (card) => card.decision === null,
  )
  useEffect(() => {
    if (askWaiting) setPanel(ASK_PANEL)
  }, [askWaiting])
  const queryClient = useQueryClient()
  const askSessionsKey = ['app-ask-sessions', slug]
  const askSessions = useQuery({
    queryKey: askSessionsKey,
    queryFn: () => chatApi(api).appAskSessions(slug),
    enabled: canAsk,
    retry: false,
  })
  const [lastQuestion, setLastQuestion] = useState('')
  const [share, setShare] = useState(readShare)
  const dockShare = askWaiting ? Math.max(share, WAITING_SHARE) : share
  const composer = useRef<ComposerHandle | null>(null)
  // A link can carry a question to start here (`?ask=`, for example from an agent flag). It only fills
  // the Ask composer, never sends it, and leaves the address so a reload or a shared link can't repeat it.
  const pendingAsk = useRef<string | null>(search.ask ?? null)
  // The app page's flags: the header chip (wide) or the ⋯ menu (phone) open one panel.
  const [flagsOpen, setFlagsOpen] = useState(false)
  const flagTab = activeTab && activeTab.id !== ROOT_TAB ? activeTab.id : null
  const defaultFlagTab = declared.find((tab) => tab.id !== ROOT_TAB)?.id ?? null
  const trustDecl = access.data?.trust ?? null
  const reportedMonth = trustPeriod(trustDecl, urlPass)
  const lastMonth = useRef<{ page: string; month: string } | null>(null)
  const monthPage = `${slug}:${activeTab?.id ?? ''}`
  if (reportedMonth) lastMonth.current = { page: monthPage, month: reportedMonth }
  const trustMonth =
    reportedMonth ?? (lastMonth.current?.page === monthPage ? lastMonth.current.month : null)
  const trustCovered = running && app?.state === 'running' && trustCovers(trustDecl, flagTab)
  const monthKey = `${monthPage}:${trustMonth ?? ''}`
  const [graceOverFor, setGraceOverFor] = useState<string | null>(null)
  const waitFrom = useRef<{ key: string; at: number } | null>(null)
  useEffect(() => {
    if (!trustCovered) return
    const before = waitFrom.current
    const at = before?.key === `${monthPage}:` ? before.at : Date.now()
    waitFrom.current = { key: monthKey, at }
    const timer = window.setTimeout(
      () => setGraceOverFor(monthKey),
      Math.max(0, at + TRUST_WAIT_MS - Date.now()),
    )
    return () => window.clearTimeout(timer)
  }, [monthKey, monthPage, trustCovered])
  const trustGraceOver = graceOverFor === monthKey || graceOverFor === `${monthPage}:`
  const awaitMonth = trustCovered && Boolean(trustDecl?.month_parameter) && trustMonth === null
  const trustQuery = useAppTrust(
    api,
    slug,
    flagTab,
    trustMonth,
    trustCovered && (!awaitMonth || trustGraceOver),
  )
  const trust = trustCovered ? trustQuery.data : undefined
  const trustWaiting = trustCovered && (awaitMonth || trustQuery.isPending)
  const holdForTrust = trustWaiting && !trustGraceOver
  const blockKind = trustBlockKind(trust)
  const anywayKey =
    trust?.applies && blockKind ? `agnes:trust-anyway:${slug}:${trust.period}:${blockKind}` : null
  const [anywayHere, setAnywayHere] = useState<string[]>([])
  const shownAnyway =
    anywayKey !== null && (anywayHere.includes(anywayKey) || storedAnyway(anywayKey))
  const trustShown = trustView(trust, { shownAnyway })
  const trustHref = (tab: string | null | undefined) => {
    if (!tab) return undefined
    const params = new URLSearchParams(urlPass ?? {})
    params.set('tab', tab)
    return `/apps/view/${encodeURIComponent(slug)}?${params.toString()}`
  }
  const trustHrefs = {
    details: trustHref(trust?.details_tab),
    sources: trustHref(trust?.sources_tab),
  }
  // A close link names its company as `focus`; a statement link as `entity`.
  // The company on screen: the address's (the app mirrors it there), or the one a close link focused.
  const flagEntity =
    urlPass?.entity ?? (frameTabId === activeTabId ? (framePass?.focus ?? null) : null)
  const pageFlagCount = usePageFlagCount(api, slug, flagTab, flagEntity, defaultFlagTab)
  const narrow = useNarrow()
  const askRoom = useRef<HTMLDivElement | null>(null)
  const besideDock = useRef<HTMLDivElement | null>(null)
  const [measureAskRoom, askRoomWidth] = useRoomWidth()
  const attachAskRoom = useCallback(
    (element: HTMLDivElement | null) => {
      askRoom.current = element
      measureAskRoom(element)
    },
    [measureAskRoom],
  )
  const [dock, dockLayout, setDock] = useDockLayout(APP_DOCK, askRoomWidth)
  const [dragWidth, setDragWidth] = useState<number | null>(null)
  const besideWidth = dragWidth ?? dock.width
  // Follows the drag live, so it stays a runtime style.
  const besideStyle = { width: besideWidth }
  const floating = dock.placement === 'float' && !narrow
  const beside = dock.placement === 'right' && !narrow
  const placeAsk = (next: DockPlacement) => {
    setDock({ placement: next })
    setPanel(ASK_PANEL)
    focusLater(() => composer.current)
  }
  const splitArea = useRef<HTMLDivElement | null>(null)
  const askChatId = ask.chatId
  const askTurnRunning = ask.session.state.turnInFlight
  useEffect(() => {
    if (askChatId && !askTurnRunning)
      void queryClient.invalidateQueries({ queryKey: ['app-ask-sessions', slug] })
  }, [askChatId, askTurnRunning, slug, queryClient])
  const [seen, setSeen] = useState<AskChat[]>([])
  useEffect(() => {
    if (!askChatId) return
    setSeen((known) =>
      known.some((chat) => chat.id === askChatId)
        ? known
        : [{ id: askChatId, title: lastQuestion, agentId: ask.agentId }, ...known],
    )
  }, [askChatId, lastQuestion, ask.agentId])
  const [archived, setArchived] = useState<ReadonlySet<string>>(() => new Set())
  const hide = (id: string, gone: boolean) =>
    setArchived((current) => {
      const next = new Set(current)
      if (gone) next.add(id)
      else next.delete(id)
      return next
    })
  const restore = useMutation({
    mutationFn: (chat: AskChat) => chatsApi(api).setArchived(chat.id, false),
    onSuccess: (_done, chat) => {
      hide(chat.id, false)
      ask.openChat(chat.id, chat.agentId ?? null)
      setPanel(ASK_PANEL)
      void queryClient.invalidateQueries({ queryKey: askSessionsKey })
    },
    onError: (error: unknown) => toast.error(humanError(error)),
    meta: { success: { inPlace: true } },
  })
  const archive = useMutation({
    mutationFn: async (chat: AskChat) => {
      try {
        await chatsApi(api).setArchived(chat.id, true)
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 404)) throw error
      }
    },
    onMutate: (chat) => hide(chat.id, true),
    onSuccess: (_done, chat) => {
      if (chat.id === ask.chatId) ask.openChat(null)
      toast(`Archived “${chat.title}”`, 'success', {
        timeout: 10000,
        action: { label: 'Undo', onClick: () => restore.mutate(chat) },
      })
      void queryClient.invalidateQueries({ queryKey: askSessionsKey })
    },
    onError: (error: unknown, chat) => {
      hide(chat.id, false)
      toast.error(humanError(error))
    },
  })
  const chats = askChatList(askSessions.data, seen, archived)
  const latest = chats[0] ?? null
  const askTitle =
    (ask.chatId ? chats.find((chat) => chat.id === ask.chatId)?.title : null) ??
    (ask.chatId ? 'Question' : 'New conversation')
  const resumeTitle = ask.chatId ? askTitle : (latest?.title ?? null)
  const resume = useRef<HTMLButtonElement | null>(null)
  const focusLater = (target: () => { focus: () => void } | null) =>
    window.requestAnimationFrame(() => target()?.focus())
  useEffect(() => {
    if (search.ask) {
      void navigate({ search: ({ ask: _done, ...rest }) => rest, replace: true })
    }
    if (search.ask) pendingAsk.current = search.ask
    const text = pendingAsk.current
    if (!text || !canAsk || !running) return
    pendingAsk.current = null
    if (ask.chatId) ask.openChat(null)
    ask.setValue(text)
    setPanel(ASK_PANEL)
    // The composer mounts once the app's tabs are known; keep trying briefly so focus lands in it.
    let tries = 0
    const focusComposer = () => {
      if (composer.current) composer.current.focus()
      else if (tries++ < 20) window.setTimeout(focusComposer, 150)
    }
    // Wait for a closing panel to hand focus back first, so the composer keeps it.
    window.setTimeout(focusComposer, 350)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs when the composer can take the question
  }, [canAsk, running, search.ask])
  const openAsk = () => {
    if (!ask.chatId && latest) ask.openChat(latest.id, latest.agentId ?? null)
    setPanel(ASK_PANEL)
  }
  const hideAsk = () => {
    setPanel(null)
    focusLater(() => resume.current)
  }
  const continueAsk = () => {
    openAsk()
    focusLater(() => composer.current)
  }
  const askSomethingNew = () => {
    ask.openChat(null)
    setPanel(ASK_PANEL)
    focusLater(() => composer.current)
  }
  useDockShortcut(canAsk, () => (panel === ASK_PANEL ? hideAsk() : continueAsk()))
  const [openedFromLink, setOpenedFromLink] = useState(false)
  const [linkedChat] = useState(() => search.chat ?? null)
  const linked = useQuery({
    queryKey: ['app-ask-linked', slug, linkedChat],
    queryFn: () => chatApi(api).appAskSession(slug, linkedChat ?? ''),
    enabled: canAsk && Boolean(linkedChat) && !openedFromLink,
    retry: false,
    staleTime: 0,
    gcTime: 0,
  })
  useEffect(() => {
    if (!linkedChat || openedFromLink) return
    if (linked.isError) {
      setOpenedFromLink(true)
      toast.error(humanError(linked.error))
      return
    }
    if (!linked.isSuccess || !linked.isFetchedAfterMount || linked.isFetching) return
    setOpenedFromLink(true)
    const row = linked.data
    if (!row) {
      toast.info('That conversation is archived or no longer exists.')
      void navigate({
        search: ({ chat: _gone, ...rest }) => rest,
        replace: true,
      })
      return
    }
    setSeen((known) =>
      known.some((chat) => chat.id === row.id)
        ? known
        : [{ id: row.id, title: row.title ?? '', agentId: row.agent_id ?? null }, ...known],
    )
    ask.openChat(row.id, row.agent_id ?? null)
    setPanel(ASK_PANEL)
  }, [
    linkedChat,
    openedFromLink,
    linked.isError,
    linked.error,
    linked.isSuccess,
    linked.isFetchedAfterMount,
    linked.isFetching,
    linked.data,
    ask,
    navigate,
  ])
  const chatInAddress = search.chat ?? null
  useEffect(() => {
    if (!openedFromLink && linkedChat) return
    if ((askChatId ?? undefined) === (chatInAddress ?? undefined)) return
    void navigate({
      search: ({ chat: _old, ...rest }) => (askChatId ? { ...rest, chat: askChatId } : rest),
      replace: true,
    })
  }, [askChatId, chatInAddress, linkedChat, openedFromLink, navigate])
  const submit = (text: string) => {
    const reply = typedAnswer(Object.values(ask.session.state.decisions), text)
    if (reply) {
      ask.session.answer(reply.requestId, reply.answers)
      setPanel(ASK_PANEL)
      return
    }
    setLastQuestion(text)
    ask.ask(text)
    setPanel(ASK_PANEL)
    focusLater(() => composer.current)
  }
  const sendAsk = useRef(submit)
  const askBusy = useRef(false)
  const lastFrameAsk = useRef(0)
  useEffect(() => {
    sendAsk.current = submit
    askBusy.current = ask.session.state.turnInFlight
  })
  const appUrl = app?.url
  const onLocation = useRef((_location: FrameLocation) => undefined as void)
  onLocation.current = (next: FrameLocation) => {
    const tab = next.tab
    if (arriving.current !== null) {
      if (tab !== arriving.current) return
      arriving.current = null
      window.clearTimeout(arrivalTimer.current)
    }
    setLocation(next)
    if (next.params !== null && !trustPeriod(trustDecl, next.params)) lastMonth.current = null
    frameShows.current = tab
    const root = rootOnly.current
    if (!root && (tab === null || !knownTabs.current.has(tab))) return
    const sameTab = root || tab === currentTab.current
    const have = urlPassRef.current
    const reported = next.params ?? (sameTab ? (have ?? {}) : {})
    const want = Object.keys(reported).length > 0 ? reported : undefined
    if (sameTab && passKey(want) === passKey(have)) return
    if (!sameTab) reportedTab.current = tab
    const page = root ? null : tab
    seenPass.current = { tab: page, key: passKey(want) }
    if (mirrored.current.size > 20) mirrored.current.clear()
    mirrored.current.add(`${page ?? ''}|${passKey(want)}`)
    void navigate({
      search: (prev) => ({ ...agnesSearch(prev), ...(page ? { tab: page } : {}), ...want }),
      replace: true,
    })
  }
  menuShownRef.current = menuShown
  const menuTold = useRef(false)
  useEffect(() => {
    if (!running || appUrl === undefined) return
    if (!menuShown && !menuTold.current) return
    menuTold.current = menuShown
    document
      .querySelector<HTMLIFrameElement>('.viewer-page__canvas iframe')
      ?.contentWindow?.postMessage(
        { type: FRAME_MENU_TYPE, shown: menuShown },
        frameOrigin(appUrl, window.location.origin),
      )
  }, [running, appUrl, menuShown])
  useEffect(() => {
    if (!running || appUrl === undefined) return
    const origin = frameOrigin(appUrl, window.location.origin)
    const sendTheme = (target: Window | null) => {
      const scheme = currentScheme(
        document.documentElement,
        window.matchMedia('(prefers-color-scheme: dark)').matches,
      )
      target?.postMessage({ type: FRAME_THEME_TYPE, scheme }, origin)
    }
    const frameWindow = () =>
      document.querySelector<HTMLIFrameElement>('.viewer-page__canvas iframe')?.contentWindow ??
      null
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== origin) return
      if (isReadyFromFrame(event.data)) {
        if (event.source === frameWindow()) navigatesInPlace.current = frameNavigates(event.data)
        sendTheme(event.source as Window | null)
        if (menuShownRef.current)
          (event.source as Window | null)?.postMessage(
            { type: FRAME_MENU_TYPE, shown: true },
            origin,
          )
        return
      }
      const location = locationFromFrame(event.data)
      if (location !== null) {
        if (event.source === frameWindow()) onLocation.current(location)
        return
      }
      const question = askFromFrame(event.data)
      if (question === null || !canAsk) return
      if (event.source !== frameWindow()) return
      if (navigator.userActivation && !navigator.userActivation.isActive) return
      const now = Date.now()
      if (!frameAskAllowed(now, lastFrameAsk.current, askBusy.current)) return
      lastFrameAsk.current = now
      sendAsk.current(question)
    }
    const watcher = new MutationObserver(() => sendTheme(frameWindow()))
    watcher.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    window.addEventListener('message', onMessage)
    return () => {
      watcher.disconnect()
      window.removeEventListener('message', onMessage)
    }
  }, [canAsk, running, appUrl])
  const commands = useAppUiCommands({
    api,
    slug,
    enabled:
      running &&
      agentAccessOn &&
      access.data?.status === 'ready' &&
      (access.data.ui_targets?.length ?? 0) > 0,
    origin: frameOrigin(appUrl ?? '', window.location.origin),
    frameWindow: () =>
      document.querySelector<HTMLIFrameElement>('.viewer-page__canvas iframe')?.contentWindow ??
      null,
    onForwarded: page.lost,
  })
  const canManage = app?.can_edit ?? (app?.my_role === 'owner' || app?.my_role === 'admin')
  const ownsAccess = app?.my_role === 'owner' || app?.my_role === 'admin'
  const headerActions = useDataAppHeaderActions(
    api,
    slug,
    app,
    canManage,
    bootstrap.user.can_chat !== false && app?.can_author !== false,
    bootstrap.switches?.data_app_trash === true,
    bootstrap.artifacts?.viewer === true,
    on,
  )
  const start = useMutation({
    mutationFn: () => startLastWorking(client, slug, app?.deployed_sha),
    meta: { success: { inPlace: true } },
    onSuccess: () => query.refetch(),
    onError: (error: unknown) => toast.error(humanError(error)),
  })
  const availability = askAvailability({
    accessStatus: access.data?.status,
    accessFailed: access.isError,
    settingsHref: sheetHref('agents'),
    brand,
    canManage,
    readOnly: ask.session.state.readOnly,
  })

  return (
    <ViewerPage
      query={{
        data: query.data,
        isPending: query.isPending,
        isError: query.isError && !query.data,
        error: query.error,
      }}
      bar={(entity) => {
        const state = appState(entity)
        const settingsHref = entity.trashed_at ? pageHref : sheetHref('about')
        // A page of the app that sits in the sidebar's app menu reads as a native Agnes page: the
        // menu's name above the page's own title, no app chrome, and a status only when something's wrong.
        const nativePage =
          menuShown &&
          activeTab !== null &&
          inMenu.has(activeTab.id) &&
          !search.ops &&
          !entity.trashed_at
        const healthy = entity.state === 'running' && answering !== false
        return {
          ...(nativePage
            ? { page: { eyebrow: menuSection?.label ?? entity.name } }
            : {
                back: { href: '/apps', label: 'All apps' },
                lead: <KindTile kind="app" size={20} />,
              }),
          title: nativePage
            ? (pageTitle ?? entity.name)
            : pageTitle
              ? `${entity.name} · ${pageTitle}`
              : entity.name,
          titleMenu: !nativePage && pageItems.length > 0,
          menuLabel: pageItems.length > 0 ? 'Pages and actions' : undefined,
          marks:
            nativePage && healthy ? undefined : entity.kind === 'linked' ? (
              linkedBadge(entity)
            ) : entity.state === 'running' && answering === false ? (
              <StatusMark tone="failed" label="Not answering" />
            ) : (
              <StatusMark tone={state.tone} label={state.label} />
            ),
          secondaryAction:
            entity.kind === 'hosted' && !entity.is_draft ? (
              <span className="tw:flex tw:items-center tw:gap-2">
                <PageFlags
                  api={api}
                  slug={slug}
                  tab={flagTab}
                  defaultTab={defaultFlagTab}
                  tabLabel={pageTitle ?? entity.name}
                  entity={flagEntity}
                  // On a phone the app bar has no room for the chip; the ⋯ menu opens the same panel.
                  chip={!narrow || nativePage}
                  open={flagsOpen}
                  onOpenChange={setFlagsOpen}
                />
                {nativePage ? null : (
                  <AccessChip
                    chip={accessChip({
                      visibility: entity.visibility,
                      dataIdentity: entity.data_identity,
                      serviceAccountName: entity.service_account?.name ?? null,
                      serviceAccountActive: entity.service_account?.active ?? null,
                      ownerName: ownerLabel(entity.owner_name, entity.owner_email),
                      isOwner: entity.my_role === 'owner',
                      canManage: ownsAccess,
                      canEdit: canManage,
                      agents: access.data
                        ? {
                            enabled: access.data.enabled,
                            ready: access.data.status === 'ready',
                            allowed: access.data.allowed_agents
                              ? access.data.allowed_agents.length
                              : null,
                          }
                        : null,
                    })}
                    href={
                      ownsAccess
                        ? sheetHref(
                            entity.visibility !== 'private' && entity.data_identity === 'owner'
                              ? 'data'
                              : 'access',
                          )
                        : null
                    }
                  />
                )}
              </span>
            ) : undefined,
          menu: [
            ...(narrow && !nativePage && pageFlagCount > 0
              ? [
                  {
                    label: `Flags on this page (${pageFlagCount})`,
                    onSelect: () => setFlagsOpen(true),
                  },
                ]
              : []),
            ...pageItems,
            ...(canOpenApp(entity)
              ? [
                  {
                    label: 'Open in a new tab',
                    href: entity.url,
                    external: true,
                    separator: pageItems.length > 0,
                  },
                ]
              : []),
            {
              label: canManage ? 'App settings' : 'Details',
              href: settingsHref,
              separator: pageItems.length > 0 && !canOpenApp(entity),
            },
            ...((pageItems.length > 0 || menuShown) && pinItems.length > 0
              ? [{ label: 'Pin to menu', items: pinItems }]
              : pinItems),
            ...(headerActions?.menu ?? []).filter(
              (item) => !('label' in item) || item.label !== 'Open in a new tab',
            ),
          ],
          primaryAction:
            canManage &&
            entity.kind === 'hosted' &&
            !entity.is_draft &&
            (entity.trashed_at || entity.state === 'created')
              ? headerActions?.primaryAction
              : undefined,
        }
      }}
      canvas={(entity) => {
        if (search.ops && canManage && entity.kind === 'hosted' && !entity.trashed_at) {
          return (
            <AppOperations
              api={api}
              app={entity}
              tab={search.ops}
              isAdmin={bootstrap.user.is_admin}
              canChat={bootstrap.user.can_chat === true}
              backHref={appHref}
            />
          )
        }
        const owner = ownerLabel(entity.owner_name, entity.owner_email)
        const blocked = unavailableView({
          name: entity.name,
          kind: entity.kind,
          state: entity.state,
          stateDetail: entity.state_detail,
          isDraft: entity.is_draft === true,
          trashed: Boolean(entity.trashed_at),
          servable,
          canManage,
          isOwner: entity.my_role === 'owner',
          canStart: Boolean(entity.deployed_sha) && entity.can_author !== false,
          ownerName: owner,
          hasOwnerEmail: Boolean(entity.owner_email),
          answering: answering ?? undefined,
        })
        if (blocked) {
          const unavailable = (
            <UnavailableState
              view={blocked}
              appName={entity.name}
              url={entity.url}
              ownerName={owner}
              ownerEmail={entity.owner_email}
              settingsHref={entity.trashed_at ? pageHref : sheetHref('about')}
              logsHref={`${appHref}${appQuery ? '&' : '?'}ops=logs`}
              pageHref={pageHref}
              starting={start.isPending}
              onStart={() => start.mutate()}
              retrying={silent.checking}
              onRetry={() => {
                silent.retry()
                setAttempt((n) => n + 1)
              }}
            />
          )
          return unavailable
        }
        if (waitingForTabs)
          return <StateView size="page" state="loading" message="Opening the app…" />
        const responderName =
          access.data?.allowed_agents?.find((agent) => agent.id === ask.agentId)?.name ?? brand
        const askBar = (
          <AskAppBar
            brand={brand}
            availability={availability}
            value={ask.value}
            onChange={ask.setValue}
            busy={ask.session.state.turnInFlight && !askTypeable}
            waiting={askWaitingOn}
            typeable={askTypeable}
            onStop={ask.session.stop}
            responder={panel === ASK_PANEL && ask.started ? responderName : null}
            context={askContext}
            composerRef={composer}
            onSubmit={(text) => {
              ask.setValue('')
              submit(text)
            }}
          />
        )
        const confirmBar = commands.confirming ? (
          <CommandConfirmBar
            command={commands.confirming}
            onAllow={commands.allow}
            onDecline={commands.decline}
          />
        ) : null
        const askOpen = panel === ASK_PANEL
        const sheet = (bottom: boolean) => (
          <AskSheet
            brand={brand}
            title={askTitle}
            responder={responderName}
            viewer={{
              name: bootstrap.user.name ?? undefined,
              email: bootstrap.user.email ?? undefined,
            }}
            session={ask.session}
            client={ask.client}
            chatId={ask.chatId}
            agentId={ask.agentId}
            chats={chats}
            moreInChats={hasOlderAskChats(askSessions.data)}
            historyFailed={askSessions.isError}
            onRetryHistory={() => void askSessions.refetch()}
            onSelect={(id, agent) => {
              ask.openChat(id, agent)
              focusLater(() => composer.current)
            }}
            onArchive={(chat) => archive.mutate(chat)}
            onPick={(text) => {
              ask.setValue(text)
              composer.current?.focus()
            }}
            onSend={submit}
            onCardSend={ask.askFromCard}
            onAskAgain={
              askAgainText
                ? () => {
                    ask.session.send(askAgainText)
                    focusLater(() => composer.current)
                  }
                : null
            }
            onSetupEngine={bootstrap.user.is_admin ? openEngineSetup : null}
            unavailable={availability.enabled ? null : availability.reason}
            onNew={askSomethingNew}
            onClose={hideAsk}
            backTo={narrow ? entity.name : null}
            placements={
              narrow
                ? null
                : {
                    current: dock.placement,
                    canDockRight: dock.canDockRight,
                    rightReason: RIGHT_TOO_NARROW,
                    onPlace: placeAsk,
                  }
            }
            share={bottom && !narrow ? dockShare : undefined}
            empty={{
              about: askContext.label,
              starters: starterQuestions(entity.name, declared),
            }}
            footer={askBar}
          />
        )
        const launcher = (
          <DockLauncher
            ref={resume}
            askLabel={
              availability.enabled
                ? askPlaceholder(
                    brand,
                    pageTab && pageTab.id !== ROOT_TAB ? pageTab.label : entity.name,
                  )
                : availability.reason
            }
            onAsk={(text) => {
              if (resumeTitle !== null) askSomethingNew()
              else continueAsk()
              // A letter typed on the bar carries on an unsent draft, never replaces it.
              if (text) ask.setValue(ask.value + text)
            }}
            resume={
              resumeTitle !== null
                ? {
                    title: resumeTitle,
                    waiting: askWaitingOn ? NEEDS[askWaitingOn] : null,
                    busy: ask.session.state.turnInFlight,
                    onOpen: continueAsk,
                  }
                : null
            }
            note={
              !availability.enabled && availability.link ? (
                <AppLink href={availability.link.href}>{availability.link.label}</AppLink>
              ) : null
            }
            shortcut={!narrow}
          />
        )
        const bottomDock = askOpen && !floating && !beside
        const withAsk = (content: ReactNode) =>
          !canAsk ? (
            <div className="tw:flex tw:min-h-0 tw:min-w-0 tw:flex-1 tw:flex-col">
              {content}
              {confirmBar}
            </div>
          ) : (
            <div ref={attachAskRoom} className="tw:flex tw:min-h-0 tw:min-w-0 tw:flex-1">
              <div
                ref={splitArea}
                className="tw:relative tw:flex tw:min-h-0 tw:min-w-0 tw:flex-1 tw:flex-col"
              >
                <div
                  className="tw:relative tw:flex tw:min-h-0 tw:flex-col tw:overflow-hidden"
                  inert={narrow && askOpen}
                  style={{
                    flex: !bottomDock ? '1 1 0%' : narrow ? '0 0 0%' : `${100 - dockShare} 1 0%`,
                  }}
                >
                  {content}
                </div>
                {confirmBar}
                {bottomDock ? (
                  <>
                    {!narrow && (
                      <DockSeam
                        orientation="horizontal"
                        label="Resize the conversation"
                        value={dockShare}
                        min={MIN_SHARE}
                        max={MAX_SHARE}
                        step={5}
                        bigStep={15}
                        measure={({ clientY }) => {
                          const box = splitArea.current?.getBoundingClientRect()
                          return box && box.height > 0
                            ? ((box.bottom - clientY) / box.height) * 100
                            : dockShare
                        }}
                        onChange={setShare}
                        onCommit={saveShare}
                        onReset={() => {
                          setShare(DEFAULT_SHARE)
                          saveShare(DEFAULT_SHARE)
                        }}
                        className="agnes-dock-seam--overlap"
                      />
                    )}
                    {sheet(true)}
                  </>
                ) : askOpen ? null : (
                  launcher
                )}
                {askOpen && floating && (
                  <DockWindow
                    label={`${brand} conversation window`}
                    box={dockLayout.float}
                    area={() => {
                      const area = splitArea.current
                      return area ? { width: area.clientWidth, height: area.clientHeight } : null
                    }}
                    onBox={(box) => setDock({ float: box })}
                    onHide={hideAsk}
                  >
                    {sheet(false)}
                  </DockWindow>
                )}
              </div>
              {askOpen && beside && (
                <div
                  ref={besideDock}
                  className="tw:relative tw:flex tw:min-h-0 tw:shrink-0 tw:flex-col tw:border-l tw:border-border"
                  style={besideStyle}
                  onKeyDown={(event) => dockEscape(event, hideAsk, () => besideDock.current)}
                >
                  <DockSeam
                    orientation="vertical"
                    label="Resize the conversation"
                    value={besideWidth}
                    min={DOCK_MIN_WIDTH}
                    max={dock.maxWidth}
                    measure={({ clientX }) => {
                      const box = askRoom.current?.getBoundingClientRect()
                      return box ? box.right - clientX : dock.width
                    }}
                    onChange={setDragWidth}
                    onCommit={(width) => {
                      setDock({ width })
                      setDragWidth(null)
                    }}
                    className="agnes-dock-beside-seam tw:absolute tw:inset-y-0"
                  />
                  {sheet(false)}
                </div>
              )}
            </div>
          )
        const open = (path: string, title: string) => (
          <AppCanvas
            key={`${attempt}:${frameVisit}`}
            grant={grant}
            target={frameTarget({ url: entity.url, slug, myRole: entity.my_role }, path)}
            title={title}
            openHref={entity.url}
            onRetry={() => {
              frameTabRef.current = currentTab.current
              frameShows.current = currentTab.current
              setFramePass(passFor.current(currentTab.current))
              setFrameTabId(currentTab.current)
              setAttempt((n) => n + 1)
            }}
            onLoadStart={setFrameLoadStart}
          />
        )
        const skipToAsk =
          canAsk && availability.enabled ? (
            <AppLink
              href="#ask-agnes"
              className="skip-link skip-link--ask"
              onClick={(event) => {
                event.preventDefault()
                if (composer.current) composer.current.focus()
                else {
                  setPanel(ASK_PANEL)
                  focusLater(() => composer.current)
                }
              }}
            >
              {`Skip to Ask ${brand}`}
            </AppLink>
          ) : null
        const canvas = frameTab
          ? open(withPass(frameTab.path, framePass), `${entity.name} — ${frameTab.label}`)
          : open(withPass('', framePass), entity.name)
        const trustCover = holdForTrust ? (
          <StateView size="page" state="loading" message="Checking the data…" />
        ) : trustShown.kind === 'stop' ? (
          <TrustStop
            view={trustShown}
            hrefs={trustHrefs}
            onShowAnyway={() => {
              if (!anywayKey) return
              setAnywayHere((keys) => [...keys, anywayKey])
              focusLater(() => document.querySelector<HTMLElement>('.trust-bar'))
              try {
                window.sessionStorage.setItem(anywayKey, '1')
              } catch {
                return
              }
            }}
          />
        ) : null
        return withAsk(
          <>
            <TrustBar view={trustShown} hrefs={trustHrefs} />
            {search.flag ? (
              <FlagBar
                key={search.flag}
                api={api}
                flagId={search.flag}
                slug={slug}
                tab={flagTab}
                defaultTab={defaultFlagTab}
                onDismissed={() => {
                  lastMonth.current = null
                  void navigate({
                    search: ({ line: _line, month: _month, ...rest }) => rest,
                    replace: true,
                  })
                }}
                onClose={() => {
                  void navigate({ search: ({ flag: _shown, ...rest }) => rest, replace: true })
                  // The close button goes away with the bar; keep focus on the page, not the body.
                  focusLater(() =>
                    document.querySelector<HTMLIFrameElement>('.viewer-page__canvas iframe'),
                  )
                }}
              />
            ) : null}
            {skipToAsk}
            <div className="trust-host">
              <div className="trust-host__frame" inert={trustCover !== null}>
                {canvas}
              </div>
              {trustCover ? <div className="trust-cover">{trustCover}</div> : null}
            </div>
          </>,
        )
      }}
      panels={() => []}
      panel={panel}
      onPanelChange={setPanel}
      loading="Loading app…"
      failed={<LoadFailed onRetry={() => void query.refetch()} />}
      notFound={notFound}
    >
      {app && search.settings && !app.trashed_at && (
        <AppSettingsSheet
          api={api}
          app={app}
          section={search.settings}
          canManage={canManage}
          isAdmin={bootstrap.user.is_admin}
          isOwner={app.my_role === 'owner'}
          canBindServiceAccount={
            bootstrap.user.is_admin && bootstrap.switches?.data_app_service_identity === true
          }
          canChat={bootstrap.user.can_chat === true}
          agentAccess={agentAccessOn}
          instanceName={bootstrap.instance.name}
          openShare={headerActions?.openShare}
          onStart={() => start.mutate()}
          starting={start.isPending}
          onSection={setSheet}
          onOps={setOps}
          onClose={() => setSheet(null)}
        />
      )}
      {headerActions?.dialog}
      {running && <span hidden data-ask-context={JSON.stringify(askContext)} />}
      {canAsk && <LeaveGuard dirty={ask.value.trim() !== ''} samePage copy={ASK_LEAVE_COPY} />}
    </ViewerPage>
  )
}

const TRUST_WAIT_MS = 4000

function storedAnyway(key: string): boolean {
  try {
    return window.sessionStorage.getItem(key) === '1'
  } catch {
    return false
  }
}
