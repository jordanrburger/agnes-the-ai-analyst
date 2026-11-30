import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { ViewerPage } from '../../patterns'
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
import { AskAppBar } from '../../features/data-app-view/AskAppBar'
import { CommandConfirmBar } from '../../features/data-app-view/CommandConfirmBar'
import { useAppUiCommands } from '../../features/data-app-view/useAppUiCommands'
import { AskPill, AskSheet, ResumeBar } from '../../features/data-app-view/AskSheet'
import {
  FloatingAsk,
  readAskMode,
  saveAskMode,
  type AskMode,
} from '../../features/data-app-view/FloatingAsk'
import { SplitHandle, readShare } from '../../features/data-app-view/SplitHandle'
import {
  askChatList,
  hasOlderAskChats,
  type AskChat,
} from '../../features/data-app-view/askHistory'
import { chatApi } from '../../features/chat/api'
import { chatsApi } from '../../features/chats/api'
import {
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
  FRAME_THEME_TYPE,
  frameAskAllowed,
  askFromFrame,
  currentScheme,
  frameOrigin,
  frameTarget,
  isIsolatedOrigin,
  isReadyFromFrame,
  pinnableTabs,
  tabsOf,
} from '../../features/data-app-view/model'
import { useAppAsk } from '../../features/data-app-view/useAppAsk'
import { usePageKnown } from '../../features/data-app-view/usePageKnown'
import { usePreviewGrant } from '../../features/data-app-view/usePreviewGrant'
import { usePinMenu } from '../../features/nav-pins/usePinMenu'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { useNarrow, type ComposerHandle } from '../../patterns'

interface ViewSearch {
  tab?: string
  chat?: string
  settings?: AppSheetSection
  ops?: AppOpsTab
}

export const Route = createFileRoute('/apps/view/$slug')({
  validateSearch: (raw: Record<string, unknown>): ViewSearch => ({
    ...(typeof raw.tab === 'string' && raw.tab ? { tab: raw.tab.slice(0, 128) } : {}),
    ...(typeof raw.chat === 'string' && raw.chat ? { chat: raw.chat.slice(0, 128) } : {}),
    ...(isAppSheetSection(raw.settings) ? { settings: raw.settings } : {}),
    ...(isAppOpsTab(raw.ops) ? { ops: raw.ops } : {}),
  }),
  remountDeps: ({ params }) => params.slug,
  component: DataAppViewRoute,
})

const ASK_PANEL = 'agnes'
const WAITING_SHARE = 65

const ASK_LEAVE_COPY = {
  title: 'Leave without sending your question?',
  body: 'The question you typed will be lost.',
  confirmLabel: 'Leave',
}

const NOT_SERVED_STATES = new Set(['stopped', 'failed', 'error'])
const WAKING_STATES = new Set(['sleeping', 'deploying'])
const WAKING_POLL_MS = 3000
const WAKING_POLL_FOR_MS = 450_000

function DataAppViewRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = dataAppDetailApi(api)
  const on = bootstrap.switches?.data_app_viewer === true
  const agentAccessOn = bootstrap.switches?.agent_data_app_access === true
  const search = Route.useSearch()
  const pinsOn = agentAccessOn
  const brand = bootstrap.instance.brand_short || 'Agnes'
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

  useEffect(() => {
    if (app) document.title = `${app.name} — ${bootstrap.instance.name}`
  }, [app, bootstrap.instance.name])

  const sheetHref = (section: AppSheetSection) => {
    const params = new URLSearchParams()
    if (search.tab) params.set('tab', search.tab)
    if (search.chat) params.set('chat', search.chat)
    params.set('settings', section)
    return `/apps/view/${encodeURIComponent(slug)}?${params.toString()}`
  }
  const pageHref = `/apps/detail/${encodeURIComponent(slug)}`
  const notFound = <StateView size="page" state="not_found" message="This app no longer exists." />

  const declared = tabsOf(access.data?.tabs, app?.name ?? 'App')
  const startTab = search.tab ? null : (declared.find((tab) => tab.id !== ROOT_TAB) ?? null)
  const activeTab = declared.find((tab) => tab.id === search.tab && tab.id !== ROOT_TAB) ?? startTab
  const waitingForTabs = running && agentAccessOn && access.isPending
  const navigate = Route.useNavigate()
  const startTabId = startTab?.id ?? null
  useEffect(() => {
    if (startTabId)
      void navigate({ search: (prev) => ({ ...prev, tab: startTabId }), replace: true })
  }, [startTabId, navigate])
  const appParams = new URLSearchParams()
  if (search.tab) appParams.set('tab', search.tab)
  if (search.chat) appParams.set('chat', search.chat)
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
    tabs: pinnableTabs(declared),
  })

  const activeAskTab = activeTab ?? declared[0] ?? null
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
  const [askMode, setAskMode] = useState<AskMode>(readAskMode)
  const narrow = useNarrow()
  const floating = askMode === 'float' && !narrow
  const switchAskMode = (mode: AskMode) => {
    saveAskMode(mode)
    setAskMode(mode)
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
  const openAsk = () => {
    if (!ask.chatId && latest) ask.openChat(latest.id, latest.agentId ?? null)
    setPanel(ASK_PANEL)
  }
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
        sendTheme(event.source as Window | null)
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
        return {
          back: { href: '/apps', label: 'All apps' },
          lead: <KindTile kind="app" size={20} />,
          title: entity.name,
          marks:
            entity.kind === 'linked' ? (
              linkedBadge(entity)
            ) : entity.state === 'running' && answering === false ? (
              <StatusMark tone="failed" label="Not answering" />
            ) : (
              <StatusMark tone={state.tone} label={state.label} />
            ),
          secondaryAction:
            entity.kind === 'hosted' && !entity.is_draft ? (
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
            ) : undefined,
          menu: [
            ...(canOpenApp(entity)
              ? [{ label: 'Open in a new tab', href: entity.url, external: true }]
              : []),
            { label: canManage ? 'Settings' : 'Details', href: settingsHref },
            ...pinItems,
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
        const sheet = (float: boolean) => (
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
            onAskAgain={
              askAgainText
                ? () => {
                    ask.session.send(askAgainText)
                    focusLater(() => composer.current)
                  }
                : null
            }
            unavailable={availability.enabled ? null : availability.reason}
            onNew={() => {
              ask.openChat(null)
              focusLater(() => composer.current)
            }}
            onClose={() => {
              setPanel(null)
              focusLater(() => resume.current ?? composer.current)
            }}
            floating={float}
            backTo={narrow ? entity.name : null}
            onToggleMode={narrow ? null : () => switchAskMode(float ? 'dock' : 'float')}
            share={float ? undefined : dockShare}
            empty={{
              about: askContext.label,
              starters: starterQuestions(entity.name, declared),
            }}
            footer={askBar}
          />
        )
        const withAsk = (content: ReactNode) =>
          !canAsk ? (
            <div className="tw:flex tw:min-h-0 tw:min-w-0 tw:flex-1 tw:flex-col">
              {content}
              {confirmBar}
            </div>
          ) : floating ? (
            <div
              ref={splitArea}
              className="tw:relative tw:flex tw:min-h-0 tw:min-w-0 tw:flex-1 tw:flex-col"
            >
              <div className="tw:relative tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-hidden">
                {content}
              </div>
              {confirmBar}
              <FloatingAsk
                area={() => splitArea.current}
                expanded={panel === ASK_PANEL}
                pill={
                  <AskPill
                    ref={resume}
                    brand={brand}
                    title={resumeTitle}
                    waiting={askWaitingOn}
                    onOpen={() => {
                      openAsk()
                      focusLater(() => composer.current)
                    }}
                  />
                }
              >
                {sheet(true)}
              </FloatingAsk>
            </div>
          ) : (
            <div ref={splitArea} className="tw:flex tw:min-h-0 tw:min-w-0 tw:flex-1 tw:flex-col">
              <div
                className="tw:relative tw:flex tw:min-h-0 tw:flex-col tw:overflow-hidden"
                inert={narrow && panel === ASK_PANEL}
                style={{
                  flex:
                    panel !== ASK_PANEL ? '1 1 0%' : narrow ? '0 0 0%' : `${100 - dockShare} 1 0%`,
                }}
              >
                {content}
              </div>
              {confirmBar}
              {panel === ASK_PANEL ? (
                <>
                  {!narrow && (
                    <SplitHandle
                      share={dockShare}
                      onChange={setShare}
                      area={() => splitArea.current}
                    />
                  )}
                  {sheet(false)}
                </>
              ) : (
                <>
                  {resumeTitle !== null && (
                    <ResumeBar
                      ref={resume}
                      title={resumeTitle}
                      waiting={askWaitingOn}
                      onOpen={openAsk}
                    />
                  )}
                  {askBar}
                </>
              )}
            </div>
          )
        const open = (path: string, title: string) => (
          <AppCanvas
            key={attempt}
            grant={grant}
            target={frameTarget({ url: entity.url, slug, myRole: entity.my_role }, path)}
            title={title}
            openHref={entity.url}
            onRetry={() => setAttempt((n) => n + 1)}
            onLoadStart={setFrameLoadStart}
          />
        )
        if (!activeTab) return withAsk(open('', entity.name))
        return withAsk(open(activeTab.path, `${entity.name} — ${activeTab.label}`))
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
