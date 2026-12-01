import { retryWhileServerIsAway } from '../../api/queryClient'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ACTIVITY_KEY, type ActivityRead } from '../../features/agents-list/activityQuery'
import { mainSessionByAgent } from '../../features/agents-list/activity'
import { seedComposerDraft } from '../../features/chat/useComposerDraft'
import { createFileRoute, useRouter } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { toast } from '../../patterns/toast'
import { agentReachKey } from '../../features/agents-list/agentQueries'
import { agentsListApi, type AgentTemplate } from '../../features/agents-list/api'
import {
  SaveTemplateDialog,
  saveTemplateProblem,
} from '../../features/agents-list/SaveTemplateDialog'
import {
  EditTemplateDialog,
  editTemplateProblem,
} from '../../features/agents-list/EditTemplateDialog'
import { NewAgentGallery } from '../../features/agents-list/NewAgentGallery'
import { TemplateDetail, useTemplateDetail } from '../../features/agents-list/TemplateDetail'
import { UpdateFromAgentDialog } from '../../features/agents-list/UpdateFromAgentDialog'
import {
  pickedCategory,
  shownSections,
  TEMPLATE_CATEGORY,
  templateFacets,
  TemplatesList,
} from '../../features/agents-list/TemplatesList'
import {
  allTemplates,
  categoriesIn,
  draftOf,
  sectionTitle,
  templateHref as hrefForTemplate,
  type AgentTemplateDetail,
  type TemplateDraft,
} from '../../features/agents-list/templateModel'
import { AgentDetail } from '../../features/agents-list/AgentDetail'
import { DefaultRunDrawer } from '../../features/agents-list/DefaultRunDrawer'
import { ConversationPane, preloadAgentChat } from '../../features/agents-list/ConversationPane'
import { canChangeLook, useAgentLook } from '../../features/agents-list/AgentLookDialog'
import { UnavailableAgentPane } from '../../features/agents-list/UnavailableAgentPane'
import {
  ConversationSkeleton,
  headerMetaFor,
  PanelSkeleton,
} from '../../features/agents-list/skeletons'
import { usePaintGate } from '../../features/agents-list/usePaintGate'
import { useRailHold } from '../../features/agents-list/useRailHold'
import { useRailOpensHere } from '../../features/agents-list/useRailOpensHere'
import { useRailAgentCount } from '../../features/agents-list/useRailAgentCount'
import type { PanelConversation, PanelFileAction } from '../../features/agent-conversation/model'
import { scheduleHintOf } from '../../features/agent-conversation/model'
import {
  noteHintFor,
  rememberScheduleHints,
  scheduleHintFor,
} from '../../features/agents-list/revealHints'
import { useAgentPanel, useHistoryStep } from '../../features/agent-conversation/useAgentPanel'
import { compactPanelApi } from '../../features/agent-panel-compact/api'
import { CompactAgentPanel } from '../../features/agent-panel-compact/CompactAgentPanel'
import { canAddConnection } from '../../features/chat-connections/access'
import { refreshAbout } from '../../features/agent-panel-compact/useSettingsSave'
import { COMPACT_DOCK_QUERY } from '../../features/agent-panel-compact/model'
import { AgentsList } from '../../features/agents-list/AgentsList'
import { SharedAgentsDialog } from '../../features/agents-list/SharedAgentsDialog'
import { SimpleAgentsList } from '../../features/agents-list/SimpleAgentsList'
import { NewAgentDialog } from '../../features/agents-list/NewAgentDialog'
import {
  finishedRunActivity,
  latestActivity,
  mainUnread,
  panelSessionFor,
  rowState,
  simpleListOrder,
} from '../../features/agents-list/activity'
import { useAgentActivity } from '../../features/agents-list/useAgentActivity'
import { useReadOnOpen } from '../../features/agents-list/useReadOnOpen'
import { TopicTree } from '../../features/agents-list/TopicTree'
import { conversationApi } from '../../features/agent-conversation/api'
import { prefetchMainHistory } from '../../features/chat/historyCache'
import type { RailConversation } from '../../features/chat/api'
import { useIdleAgentHistories } from '../../features/agents-list/useIdleAgentHistories'
import type { TopicItem } from '../../features/agent-conversation/model'
import { startTopic } from '../../features/agent-conversation/startTopic'
import { AgentsWelcome } from '../../features/agents-list/AgentsWelcome'
import { useMotionEnv } from '../../patterns/motion/motionEnv'
import {
  clearAttention,
  syncAgentsBadge,
  unsettled,
  usePendingAcks,
  withPending,
} from '../../features/agents-list/pendingAcks'
import {
  builderRetired,
  AGENT_FACETS,
  OWNER_MINE,
  OWNER_SHARED,
  GROUPINGS,
  ORDERINGS,
  agentDisplayName,
  settingsHref,
  copyMadeWords,
  agentStatus,
  arrangeAgents,
  groupAgents,
  inView,
  isRecipient,
  matchesAgent,
  needsYou,
  orderAgents,
  searchText,
  toAgentView,
  type AgentGrouping,
  type AgentIndexRow,
  type AgentOrdering,
  type AgentView,
} from '../../features/agents-list/model'
import { byNextRun } from '../../features/agents-list/nextRun'
import { landingAgent, readLastOpen, rememberLastOpen } from '../../features/agents-list/landing'
import { agentSchedulesApi } from '../../features/agent-schedules/api'
import type { ScheduleRow } from '../../features/agent-schedules/types'
import { ApiError } from '../../api/errors'
import { ShareDialog } from '../../features/share-dialog/ShareDialog'
import { Note } from '../../patterns/Note'
import { dialogOpener } from '../../patterns/DialogShell'
import { SplitView } from '../../patterns/SplitView'
import { StateView } from '../../patterns/StateView'
import { PickAgent, PickTemplate } from '../../features/agents-list/paneStates'
import {
  AppLink,
  ConfirmAction,
  SPLIT_QUERY,
  useNarrow,
  type FacetSelection,
  type OverflowMenuItem,
} from '../../patterns'
import { applyFacets } from '../../patterns/facets'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { humanError } from '../../api/errorMessages'
import { clearWhenChanged } from '../../patterns/listState'
import { defaultAgentChatPath } from '../../features/chat-connections/returnParams'

type AgentsSearch = {
  q?: string
  ask?: string
  brief?: string
  open?: string
  session?: string
  run?: string
  share?: string
  from_template?: string
  group?: string
  order?: string
  layout?: string
  status?: string
  drafts?: string
  owner?: string
  view?: string
  section?: string
  schedule?: string
  focus?: string
  drawer?: string
  tpl?: string
  category?: string
  topics_q?: string
  runs_q?: string
}

function validateSearch(raw: Record<string, unknown>): AgentsSearch {
  const pick = (key: string) =>
    typeof raw[key] === 'string' && raw[key] ? (raw[key] as string) : undefined
  const out: AgentsSearch = {}
  for (const key of [
    'q',
    'ask',
    'brief',
    'open',
    'session',
    'run',
    'share',
    'from_template',
    'group',
    'order',
    'layout',
    'status',
    'drafts',
    'owner',
    'view',
    'section',
    'schedule',
    'focus',
    'drawer',
    'tpl',
    'category',
    'topics_q',
    'runs_q',
  ] as const) {
    const value = pick(key)
    if (value) out[key] = value
  }
  return out
}

export const Route = createFileRoute('/agents/')({
  search: { middlewares: [clearWhenChanged('open', ['topics_q', 'runs_q'])] },
  validateSearch,
  component: AgentsRoute,
})

const QUERY_KEY = ['agents-index'] as const
const SCHEDULES_KEY = ['agent-schedules'] as const
const NO_SCHEDULES: readonly ScheduleRow[] = []

const keepsConversation = (search: object, agents: readonly AgentIndexRow[] | undefined) => {
  const next = search as AgentsSearch
  const target = agents?.find((a) => a.id === next.open || a.slug === next.open)
  return (
    Boolean(next.open) &&
    !next.schedule &&
    !next.drawer &&
    next.view !== 'templates' &&
    !(target && agentStatus(target).key === 'paused')
  )
}
const TEMPLATE_GONE =
  "We couldn't find that template. It may have been deleted or not shared with you."
const ADMIN_HINT_KEY = 'agnes.agents.adminHintDismissed'
const BAD_LINK = "We couldn't open that agent. It may have been deleted or not shared with you."

function deleteTemplateBody(used: number): string {
  const times = used === 1 ? 'It was used once. ' : used > 1 ? `It was used ${used} times. ` : ''
  return `Nobody can start a new agent from it any more. ${times}Agents already made from it keep working and don’t change.`
}

function readFlag(key: string): boolean {
  try {
    return localStorage.getItem(key) === '1'
  } catch {
    return false
  }
}

function writeFlag(key: string) {
  try {
    localStorage.setItem(key, '1')
  } catch {
    return
  }
}

function AgentsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const router = useRouter()
  const drawerPushed = useRef(false)
  useEffect(() => {
    if (!search.drawer) drawerPushed.current = false
    else if (!drawerPushed.current)
      void navigate({ search: (s) => ({ ...s, drawer: undefined }), replace: true })
  }, [search.drawer, navigate])
  const onDrawerStep = (open: boolean) => {
    if (open) {
      drawerPushed.current = true
      void navigate({ search: (s) => ({ ...s, drawer: 'runs' }) })
    } else if (drawerPushed.current) {
      drawerPushed.current = false
      router.history.back()
    } else {
      void navigate({ search: (s) => ({ ...s, drawer: undefined }), replace: true })
    }
  }
  const client = useMemo(() => agentsListApi(api), [api])
  const queryClient = useQueryClient()
  const connectionMarks = bootstrap.switches?.agent_chat_setup === true
  const brand = bootstrap.instance.brand_short || bootstrap.instance.brand || 'Agnes'
  const userId = bootstrap.user.id ?? bootstrap.user.email ?? ''
  const landingHeld = useRef(false)

  const { open: paintGate, release: releasePaint } = usePaintGate()
  useEffect(() => {
    if (paintGate) preloadAgentChat()
  }, [paintGate])
  const index = useQuery({
    queryKey: QUERY_KEY,
    queryFn: client.index,
    refetchInterval: 30_000,
  })
  const { refetch: refetchIndex } = index
  const scheduleClient = useMemo(() => agentSchedulesApi(api), [api])
  const ownerSchedules = useQuery({
    queryKey: SCHEDULES_KEY,
    queryFn: scheduleClient.list,
    refetchInterval: 30_000,
  })
  const templateQuery = useQuery({
    queryKey: ['agent-templates'],
    queryFn: client.templateCatalog,
    staleTime: 60_000,
    enabled: paintGate,
  })
  const templateSections = useMemo(() => templateQuery.data?.sections ?? [], [templateQuery.data])
  const templateList = useMemo(() => allTemplates(templateSections), [templateSections])

  const grouping: AgentGrouping = GROUPINGS.some((g) => g.value === search.group)
    ? (search.group as AgentGrouping)
    : 'none'
  const ordering: AgentOrdering = ORDERINGS.some((o) => o.value === search.order)
    ? (search.order as AgentOrdering)
    : 'name'
  const showDrafts = search.drafts !== 'hide'
  const selection: FacetSelection = useMemo(
    () => ({
      status: search.status ? search.status.split(',') : [],
      owner: search.owner ? search.owner.split(',') : [],
    }),
    [search.status, search.owner],
  )
  const nextLook = useMotionEnv().look
  const simpleList = bootstrap.switches?.simple_agents_list ?? false
  const galleryTemplates = nextLook || simpleList
  const linkedView = toAgentView(search.view)
  const view: AgentView = simpleList
    ? 'all'
    : ((linkedView === 'templates' && nextLook ? null : linkedView) ?? 'all')
  const strayView = search.view !== undefined && search.view !== (view === 'all' ? undefined : view)
  useEffect(() => {
    if (!strayView) return
    const owner =
      search.view === 'mine' ? OWNER_MINE : search.view === 'shared' ? OWNER_SHARED : undefined
    void navigate({
      replace: true,
      search: (s) => ({ ...s, view: view === 'all' ? undefined : view, owner: owner ?? s.owner }),
    })
  }, [strayView, view, search.view, navigate])
  const setView = (next: AgentView, replace = false) => {
    if (next === view) return
    setBadLink(false)
    landingHeld.current = false
    void navigate({
      replace,
      search: (s) => ({
        ...s,
        view: next === 'all' ? undefined : next,
        schedule: undefined,
        drawer: undefined,
        tpl: undefined,
        category: undefined,
      }),
    })
  }
  const setSearch = (patch: Partial<AgentsSearch>) =>
    void navigate({ search: (s) => ({ ...s, ...patch }), replace: true })
  const setGrouping = (value: AgentGrouping) =>
    setSearch({ group: value === 'none' ? undefined : value })
  const setOrdering = (value: AgentOrdering) =>
    setSearch({ order: value === 'name' ? undefined : value })
  const setShowDrafts = (show: boolean) => setSearch({ drafts: show ? undefined : 'hide' })
  const setSelection = (next: FacetSelection) =>
    setSearch({
      status: next.status?.length ? next.status.join(',') : undefined,
      owner: next.owner?.length ? next.owner.join(',') : undefined,
    })
  const [badLink, setBadLink] = useState(false)
  const deletedIds = useRef(new Set<string>())
  const recheckedOpen = useRef<string | null>(null)
  const adminHintKey = `${ADMIN_HINT_KEY}:${userId}`
  const [adminHintHidden, setAdminHintHidden] = useState(() => readFlag(adminHintKey))
  const [sharing, setSharing] = useState<AgentIndexRow | null>(null)
  const openShareRef = useRef<(agent: AgentIndexRow) => void>(() => undefined)
  const [templating, setTemplating] = useState<AgentIndexRow | null>(null)
  const { openLook, lookDialog } = useAgentLook(client, brand)
  const [sharingTemplate, setSharingTemplate] = useState<{ id: string; name: string } | null>(null)
  const [deleting, setDeleting] = useState<AgentIndexRow | null>(null)
  const [sharedOpen, setSharedOpen] = useState(false)
  const [listingError, setListingError] = useState<string | undefined>()
  const [picking, setPicking] = useState(false)
  const [picked, setPicked] = useState<string | null>(null)
  const [editingTemplate, setEditingTemplate] = useState<AgentTemplateDetail | null>(null)
  const [refreshingTemplate, setRefreshingTemplate] = useState<AgentTemplateDetail | null>(null)
  const [deletingTemplate, setDeletingTemplate] = useState<AgentTemplateDetail | null>(null)
  const openGallery = (templateId: string | null = null) => {
    setPicked(templateId)
    setPicking(true)
  }

  const settleAcks = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: SCHEDULES_KEY }),
      queryClient.invalidateQueries({ queryKey: QUERY_KEY }),
    ])
  const acks = usePendingAcks({
    scheduleClient,
    toast,
    onDone: (count) => {
      if (typeof count === 'number') syncAgentsBadge(count)
      return settleAcks()
    },
    onFailed: (ack, e) => {
      toast(`Could not mark “${ack.name}” as handled: ${humanError(e)}`, 'error')
      return settleAcks()
    },
  })
  const isHandled = acks.isHandled
  const schedulesByAgent = useMemo(() => {
    const out = new Map<string, ScheduleRow[]>()
    for (const raw of ownerSchedules.data?.data ?? []) {
      const s = isHandled(raw) ? clearAttention(raw) : raw
      out.set(s.agent_id, [...(out.get(s.agent_id) ?? []), s])
    }
    return out
  }, [ownerSchedules.data, isHandled])
  useEffect(() => {
    if (!ownerSchedules.data || !index.data) return
    rememberScheduleHints(
      Object.fromEntries(
        index.data.agents.map((agent) => [
          agent.id,
          scheduleHintOf(schedulesByAgent.get(agent.id) ?? NO_SCHEDULES),
        ]),
      ),
    )
  }, [ownerSchedules.data, index.data, schedulesByAgent])
  const pendingAcks = useMemo(
    () => unsettled(acks.pending, index.dataUpdatedAt),
    [acks.pending, index.dataUpdatedAt],
  )
  const defaultAgent = useMemo(() => index.data?.agents.find((a) => a.is_default), [index.data])
  const agents = useMemo(
    () =>
      index.data
        ? withPending(
            index.data.agents.filter((a) => !a.is_default),
            pendingAcks,
            schedulesByAgent,
          )
        : undefined,
    [index.data, pendingAcks, schedulesByAgent],
  )
  const rows = useMemo(() => orderAgents(agents ?? [], ordering, brand), [agents, ordering, brand])
  const { activity, mainSessions, byAgent, conversations, markRead, markUnread } =
    useAgentActivity(api)
  const railRows = useQuery<RailConversation[]>({ queryKey: ['chat', 'rail'], enabled: false }).data
  const mainSessionOf = (ref: string): string | undefined =>
    mainSessions.get(ref) ??
    railRows?.find((row) => row.agent_id === ref || row.agent_slug === ref)?.session_id
  const prefetchSession =
    search.open &&
    !search.session &&
    !search.ask &&
    !search.schedule &&
    !search.drawer &&
    search.view !== 'templates'
      ? mainSessionOf(search.open)
      : undefined
  useEffect(() => {
    if (prefetchSession) void prefetchMainHistory(queryClient, api, prefetchSession)
  }, [prefetchSession, queryClient, api])
  const [historyPainted, setHistoryPainted] = useState(false)
  const [conversationShown, setConversationShown] = useState(false)
  const onRevealed = useCallback(() => setConversationShown(true), [])
  const onHistoryPainted = useCallback(() => {
    setHistoryPainted(true)
    releasePaint()
  }, [releasePaint])
  const agentSessions = useMemo(
    () =>
      mainSessions.size > 0
        ? [...mainSessions.values()]
        : (railRows ?? []).map((row) => row.session_id),
    [mainSessions, railRows],
  )
  useIdleAgentHistories(
    api,
    agentSessions,
    search.open ? mainSessionOf(search.open) : undefined,
    conversationShown && bootstrap.user.can_chat === true,
  )
  const agnesHere = simpleList && conversations === true
  const agnesPending = simpleList && conversations === undefined
  const runActivity = useMemo(
    () =>
      finishedRunActivity(
        new Map(
          [...schedulesByAgent].map(([agentId, rows]) => [agentId, rows.map((r) => r.last_run)]),
        ),
      ),
    [schedulesByAgent],
  )
  const simpleRows = useMemo(
    () =>
      simpleList
        ? simpleListOrder(
            defaultAgent,
            (agents ?? []).filter((a) => a.listed !== false),
            latestActivity(activity, runActivity),
            brand,
          )
        : [],
    [simpleList, defaultAgent, agents, activity, runActivity, brand],
  )
  const listable = simpleList && Boolean(index.data?.listing_available)
  const sharedAgents = useMemo(
    () => (listable ? (agents ?? []).filter(isRecipient) : []),
    [listable, agents],
  )
  const openable = useMemo(
    () => (agnesHere && defaultAgent && agents ? [defaultAgent, ...agents] : agents),
    [agnesHere, defaultAgent, agents],
  )

  useEffect(() => {
    if (!search.open || !search.section) return
    if (bootstrap.switches?.agent_builder_retired) {
      void navigate({ search: (s) => ({ ...s, section: undefined }), replace: true })
      return
    }
    const q = new URLSearchParams({ open: search.open, section: search.section })
    if (search.schedule) q.set('schedule', search.schedule)
    if (search.focus) q.set('focus', search.focus)
    window.location.replace(`/agents/build?${q.toString()}`)
  }, [
    search.open,
    search.section,
    search.schedule,
    search.focus,
    bootstrap.switches?.agent_builder_retired,
    navigate,
  ])

  useEffect(() => {
    if (!openable || agnesPending) return
    if (!search.open || search.section) return
    if (
      !agnesHere &&
      defaultAgent &&
      (search.open === defaultAgent.id || search.open === defaultAgent.slug)
    ) {
      if (!search.run) window.location.replace(defaultAgentChatPath(window.location.search))
      return
    }
    const target =
      openable.find((a) => a.id === search.open) ?? openable.find((a) => a.slug === search.open)
    if (target && target.id !== search.open) {
      if (paintGate) void navigate({ search: (s) => ({ ...s, open: target.id }), replace: true })
    } else if (target && search.share && target.mine && target.ownership.kind === 'mine') {
      openShareRef.current(target)
      void navigate({ search: (s) => ({ ...s, share: undefined }), replace: true })
    } else if (target && search.share) {
      toast('Only its owner can share this agent.')
      void navigate({ search: (s) => ({ ...s, share: undefined }), replace: true })
    } else if (target) {
      return
    } else if (deletedIds.current.has(search.open)) {
      void navigate({ search: (s) => ({ ...s, open: undefined }), replace: true })
    } else if (index.isFetching) {
      return
    } else if (recheckedOpen.current !== search.open) {
      recheckedOpen.current = search.open
      void refetchIndex()
    } else if (index.data?.is_admin) {
      window.location.replace(`/admin/agents#agent-${encodeURIComponent(search.open)}`)
    } else {
      toast(BAD_LINK)
      setBadLink(true)
      void navigate({ search: (s) => ({ ...s, open: undefined, share: undefined }), replace: true })
    }
  }, [
    openable,
    agnesHere,
    agnesPending,
    defaultAgent,
    index.data?.is_admin,
    index.dataUpdatedAt,
    index.isFetching,
    refetchIndex,
    paintGate,
    search.open,
    search.run,
    search.section,
    search.share,
    navigate,
  ])

  useEffect(() => {
    if (!search.from_template) return
    setPicked(null)
    setPicking(true)
    void navigate({ search: (s) => ({ ...s, from_template: undefined }), replace: true })
  }, [search.from_template, navigate])

  const [linkedPick, setLinkedPick] = useState<string | null>(null)
  const linkedPickDetail = useTemplateDetail(client, galleryTemplates ? linkedPick : null)
  useEffect(() => {
    if (!(linkedPickDetail.error instanceof ApiError) || linkedPickDetail.error.status !== 404)
      return
    toast(TEMPLATE_GONE)
    setPicked(null)
    setLinkedPick(null)
  }, [linkedPickDetail.error])

  useEffect(() => {
    if (!galleryTemplates || linkedView !== 'templates') return
    setPicked(search.tpl ?? null)
    setLinkedPick(search.tpl ?? null)
    setPicking(true)
    void navigate({
      search: (s) => ({ ...s, view: undefined, tpl: undefined, category: undefined, q: undefined }),
      replace: true,
    })
  }, [galleryTemplates, linkedView, search.tpl, navigate])

  const linkedTemplate = useTemplateDetail(
    client,
    toAgentView(search.view) === 'templates' && search.tpl ? search.tpl : null,
  )
  useEffect(() => {
    if (!search.tpl || !(linkedTemplate.error instanceof ApiError)) return
    if (linkedTemplate.error.status !== 404) return
    toast(TEMPLATE_GONE)
    void navigate({ search: (s) => ({ ...s, tpl: undefined }), replace: true })
  }, [search.tpl, linkedTemplate.error, navigate])

  const narrow = useNarrow(SPLIT_QUERY)
  const returnFocus = useRef<HTMLElement | null>(null)
  const rememberFocus = () => {
    returnFocus.current = dialogOpener()
  }
  const restoreFocus = () => {
    const target = returnFocus.current
    returnFocus.current = null
    window.setTimeout(() => target?.isConnected && target.focus(), 0)
  }
  const openShare = (agent: AgentIndexRow) => {
    rememberFocus()
    setSharing(agent)
  }
  useEffect(() => {
    openShareRef.current = openShare
  })

  const openDelete = (agent: AgentIndexRow) => {
    rememberFocus()
    setDeleting(agent)
  }

  useEffect(() => {
    try {
      const keep = new URLSearchParams(window.location.search)
      for (const key of [
        'open',
        'share',
        'from_template',
        'section',
        'schedule',
        'focus',
        'owner',
        'drawer',
      ]) {
        keep.delete(key)
      }
      sessionStorage.setItem('agnes.agents.listSearch', keep.toString())
    } catch {
      return
    }
  }, [search])

  const remove = useMutation({
    mutationFn: async (agent: AgentIndexRow) => {
      try {
        await client.remove(agent.id)
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 404)) throw e
      }
    },
    onSuccess: (_, agent) => {
      deletedIds.current.add(agent.id)
      if (search.open === agent.id) {
        void navigate({ search: (s) => ({ ...s, open: undefined }), replace: true })
      }
      queryClient.setQueryData(QUERY_KEY, (old: typeof index.data) =>
        old ? { ...old, agents: old.agents.filter((a) => a.id !== agent.id) } : old,
      )
      setDeleting(null)
      toast(`Deleted “${agent.name}”.`, 'success')
    },
    onError: (e: Error) => toast('Could not delete the agent: ' + humanError(e), 'error'),
  })

  const setListedIn = (agentId: string, listed: boolean) =>
    queryClient.setQueryData(QUERY_KEY, (old: typeof index.data) =>
      old
        ? { ...old, agents: old.agents.map((a) => (a.id === agentId ? { ...a, listed } : a)) }
        : old,
    )
  const listing = useMutation({
    mutationFn: ({ agent, listed }: { agent: AgentIndexRow; listed: boolean }) =>
      client.setListed(agent.id, listed),
    onMutate: ({ agent, listed }) => {
      setListingError(undefined)
      setListedIn(agent.id, listed)
    },
    onSuccess: (_, { agent, listed }) => {
      const name = agentDisplayName(agent, brand)
      toast(
        listed ? `Added “${name}” to your list.` : `Removed “${name}” from your list.`,
        'success',
        {
          action: { label: 'Undo', onClick: () => toggleListed(agent, !listed) },
        },
      )
    },
    onError: (e: Error, { agent, listed }) => {
      setListedIn(agent.id, !listed)
      const message = 'Could not change your list: ' + humanError(e)
      if (sharedOpen) setListingError(message)
      else toast(message, 'error')
    },
    onSettled: () => void queryClient.invalidateQueries({ queryKey: QUERY_KEY }),
  })
  const toggleListed = (agent: AgentIndexRow, listed: boolean) => listing.mutate({ agent, listed })
  const listingItems = (agent: AgentIndexRow): OverflowMenuItem[] =>
    listable && isRecipient(agent)
      ? [
          agent.listed === false
            ? { label: 'Add to your list', onSelect: () => toggleListed(agent, true) }
            : { label: 'Remove from your list', onSelect: () => toggleListed(agent, false) },
        ]
      : []

  const duplicate = useMutation({
    mutationFn: (agent: AgentIndexRow) => client.duplicate(agent.id),
    onSuccess: async (copy) => {
      await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      const words = copyMadeWords(copy)
      toast(
        words.text,
        'success',
        words.leftOut
          ? {
              action: {
                label: builderRetired() ? 'Open agent' : 'Edit agent',
                onClick: () => window.location.assign(settingsHref(copy)),
              },
            }
          : {},
      )
      const keepView = view === 'all' && !selection.owner?.includes(OWNER_SHARED)
      landingHeld.current = false
      setBadLink(false)
      void navigate({
        search: (s) => ({
          ...s,
          open: copy.id,
          session: undefined,
          run: undefined,
          schedule: undefined,
          drawer: undefined,
          ...(keepView
            ? {}
            : { view: undefined, owner: undefined, tpl: undefined, category: undefined }),
        }),
      })
    },
    onError: (e: Error) => toast('Could not duplicate the agent: ' + humanError(e), 'error'),
  })

  const [naming, setNaming] = useState(false)
  const [renamingId, setRenamingId] = useState<string | null>(null)
  const retiredBuilder = bootstrap.switches?.agent_builder_retired ?? false
  const oneClick = retiredBuilder && (bootstrap.switches?.agent_chat_setup ?? false)
  const startNew = () =>
    oneClick ? createNow.mutate() : simpleList ? setNaming(true) : openGallery()
  const openAgentById = (id: string) => {
    landingHeld.current = false
    setBadLink(false)
    void navigate({
      search: (s) => ({
        ...s,
        open: id,
        session: undefined,
        run: undefined,
        schedule: undefined,
        drawer: undefined,
      }),
    })
  }
  const create = useMutation({
    mutationFn: (name: string) => client.create(name),
    meta: { success: 'Agent created.' },
    onSuccess: async (created) => {
      setNaming(false)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: QUERY_KEY }),
        queryClient.invalidateQueries({ queryKey: ACTIVITY_KEY }),
      ])
      openAgentById(created.id)
    },
  })
  const createNow = useMutation({
    mutationFn: () => client.create('', { createdVia: 'agents_plus' }),
    meta: { success: 'Agent created.' },
    onSuccess: async (created) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: QUERY_KEY }),
        queryClient.invalidateQueries({ queryKey: ACTIVITY_KEY }),
      ])
      const brief = search.brief
      const rows = queryClient.getQueryData<ActivityRead>(ACTIVITY_KEY)?.rows ?? []
      const main = brief ? mainSessionByAgent(rows).get(created.id) : undefined
      if (brief && main) {
        seedComposerDraft(bootstrap.user.email ?? '', main, brief)
        landingHeld.current = false
        void navigate({
          search: (s) => ({
            ...s,
            brief: undefined,
            open: created.id,
            session: main,
            run: undefined,
            schedule: undefined,
            drawer: undefined,
          }),
        })
        return
      }
      openAgentById(created.id)
    },
  })
  const fromTemplate = useMutation({
    mutationFn: async (template: { id: string; name: string }) => {
      const created = await client.create('', {
        createdVia: 'agents_plus',
        templateId: template.id,
      })
      await client.applyTemplate(created.id, template.id)
      return created
    },
    meta: { success: 'Agent created from the template.' },
    onSuccess: async (created) => {
      setPicking(false)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: QUERY_KEY }),
        queryClient.invalidateQueries({ queryKey: ACTIVITY_KEY }),
      ])
      openAgentById(created.id)
    },
  })
  const briefStarted = useRef<string | null>(null)
  useEffect(() => {
    if (!oneClick || !search.brief || search.open) return
    if (briefStarted.current === search.brief) return
    briefStarted.current = search.brief
    createNow.mutate()
  }, [oneClick, search.brief, search.open, createNow])
  useEffect(() => {
    if (!search.brief || !search.open) return
    void navigate({ search: (s) => ({ ...s, brief: undefined }), replace: true })
  }, [search.brief, search.open, navigate])
  const rename = useMutation({
    mutationFn: ({ agent, name }: { agent: AgentIndexRow; name: string }) =>
      client.rename(agent.id, name),
    meta: { success: 'Agent renamed.' },
    onMutate: ({ agent, name }) => {
      queryClient.setQueryData(QUERY_KEY, (old: typeof index.data) =>
        old
          ? { ...old, agents: old.agents.map((a) => (a.id === agent.id ? { ...a, name } : a)) }
          : old,
      )
    },
    onError: (e: Error) => {
      toast('Could not rename the agent: ' + humanError(e), 'error')
    },
    onSettled: () => void queryClient.invalidateQueries({ queryKey: QUERY_KEY }),
  })
  const readItems = (agent: AgentIndexRow): OverflowMenuItem[] => {
    const conversation = byAgent.get(agent.id)
    if (!conversation) return []
    const unread = mainUnread(conversation)
    return [
      {
        label: unread ? 'Mark as read' : 'Mark as unread',
        onSelect: () =>
          void (unread ? markRead(agent.id) : markUnread(agent.id)).catch((e: Error) =>
            toast('Could not change the unread mark: ' + humanError(e), 'error'),
          ),
      },
    ]
  }
  const simpleMenuFor = (agent: AgentIndexRow): OverflowMenuItem[] => {
    if (agent.is_default) return readItems(agent)
    const own = agent.mine && agent.ownership.kind === 'mine'
    return [
      ...readItems(agent),
      ...(own && agent.editable
        ? [{ label: 'Rename', onSelect: () => setRenamingId(agent.id) }]
        : []),
      ...(own && agent.deletable
        ? [{ label: 'Delete…', danger: true, onSelect: () => openDelete(agent) }]
        : []),
      ...listingItems(agent),
    ]
  }

  const templateHref = (template: AgentTemplate) => hrefForTemplate(template)

  const canChat = Boolean(index.data?.chat_enabled && index.data?.can_chat)
  const saveTemplate = useMutation({
    mutationFn: ({
      agent,
      draft,
    }: {
      agent: AgentIndexRow
      draft: { name: string; description: string }
    }) => client.saveTemplate(agent.id, draft),
    onSuccess: async (template) => {
      setTemplating(null)
      await queryClient.invalidateQueries({ queryKey: ['agent-templates'] })
      toast('Saved as a template. Only you can use it until you share it.', 'success')
      if (galleryTemplates) {
        openGallery(template.id)
        return
      }
      void navigate({
        search: (s) => ({
          ...s,
          view: 'templates',
          tpl: template.id,
          open: undefined,
          schedule: undefined,
          drawer: undefined,
        }),
      })
    },
  })
  const openSaveTemplate = (agent: AgentIndexRow) => {
    rememberFocus()
    saveTemplate.reset()
    setTemplating(agent)
  }

  const menuFor = (agent: AgentIndexRow): OverflowMenuItem[] => {
    const items: OverflowMenuItem[] = []
    if (agent.mine && agent.ownership.kind === 'mine') {
      if (!agent.personal_agent)
        items.push({
          label: 'Share…',
          onSelect: () => openShare(agent),
        })
      if (canChangeLook(agent))
        items.push({ label: 'Change look…', onSelect: () => openLook(agent) })
      if (!retiredBuilder)
        items.push({ label: 'Save as template…', onSelect: () => openSaveTemplate(agent) })
    }
    if (agent.deletable && agent.ownership.kind === 'mine') {
      items.push({ label: 'Delete', danger: true, onSelect: () => openDelete(agent) })
    }
    return [...items, ...listingItems(agent)]
  }

  const scheduled = useMemo(() => new Set(schedulesByAgent.keys()), [schedulesByAgent])
  const schedulesNeedingYou = Math.max(
    0,
    (index.data?.attention_total ??
      (index.data?.agents ?? []).reduce((n, a) => n + a.attention, 0)) -
      (defaultAgent?.attention ?? 0) -
      pendingAcks.size,
  )
  const badgeTouched = useRef(false)
  useEffect(() => {
    if (pendingAcks.size > 0) badgeTouched.current = true
    if (!badgeTouched.current || !index.data) return
    syncAgentsBadge(schedulesNeedingYou)
  }, [pendingAcks.size, schedulesNeedingYou, index.data])
  const needsYouCount = useMemo(() => rows.filter(needsYou).length, [rows])
  const visible = useMemo(
    () =>
      (view === 'scheduled' ? rows : applyFacets(rows, AGENT_FACETS, selection)).filter(
        (a) => inView(a, view, scheduled) && matchesAgent(a, search.q ?? '', brand),
      ),
    [rows, selection, view, scheduled, search.q, brand],
  )
  const arranged = useMemo(
    () =>
      arrangeAgents(visible, view !== 'all' || showDrafts || Boolean(search.q?.trim()), ordering),
    [visible, view, showDrafts, search.q, ordering],
  )
  const groups = useMemo(
    () => (view === 'all' ? groupAgents(arranged, grouping) : undefined),
    [arranged, grouping, view],
  )
  const nextRuns = useMemo(
    () =>
      view === 'scheduled'
        ? byNextRun(visible, schedulesByAgent, new Date())
        : { active: [], paused: [] },
    [view, visible, schedulesByAgent],
  )
  const scheduleOwner = search.schedule
    ? (ownerSchedules.data?.data ?? []).find((s) => s.id === search.schedule)?.agent_id
    : undefined
  const scheduleAgent = scheduleOwner === defaultAgent?.id ? undefined : scheduleOwner
  const openId = search.open ?? scheduleAgent
  const shownIds = useMemo(() => new Set(visible.map((a) => a.id)), [visible])
  const openAgent =
    (openable ?? []).find(
      (a) =>
        (a.id === openId || a.slug === openId) &&
        (shownIds.has(a.id) ||
          a.is_default ||
          search.open === a.id ||
          search.open === a.slug ||
          scheduleAgent === a.id),
    ) ?? null
  const openScheduleHint =
    openAgent && ownerSchedules.isPending && noteHintFor(openAgent.id) === false
      ? scheduleHintFor(openAgent.id)
      : undefined
  useReadOnOpen(
    simpleList ? openAgent?.id : undefined,
    openAgent ? byAgent.get(openAgent.id) : undefined,
    markRead,
  )
  const defaultRunId =
    !agnesHere &&
    !agnesPending &&
    defaultAgent &&
    search.run &&
    (search.open === defaultAgent.id || search.open === defaultAgent.slug)
      ? search.run
      : null
  const close = () => {
    const from = search.open
    landingHeld.current = true
    void navigate({
      search: (s) => ({
        ...s,
        open: undefined,
        session: undefined,
        run: undefined,
        schedule: undefined,
        drawer: undefined,
      }),
      replace: true,
    })
    window.setTimeout(() => {
      if (from)
        document.querySelector<HTMLElement>(`[data-agent-row="${CSS.escape(from)}"]`)?.focus()
    }, 0)
  }

  const agentPanel = useAgentPanel(true, COMPACT_DOCK_QUERY)
  const panelApi = useMemo(() => compactPanelApi(api), [api])
  const [reported, setReported] = useState<{ agentId: string; sessionId: string | null } | null>(
    null,
  )
  const panelSession = openAgent
    ? panelSessionFor(openAgent.id, reported, search.session, mainSessions)
    : (search.session ?? null)
  const [shownConversation, setShownConversation] = useState<
    (PanelConversation & { agentId: string }) | null
  >(null)
  const [fileAction, setFileAction] = useState<{ n: number; request: PanelFileAction } | null>(null)
  const [connectionPick, setConnectionPick] = useState(0)
  const [connectable, setConnectable] = useState<ReadonlyMap<string, boolean>>(() => new Map())
  const panelConversation =
    openAgent &&
    shownConversation?.agentId === openAgent.id &&
    shownConversation.sessionId === panelSession
      ? {
          ...shownConversation,
          act: (request: PanelFileAction) =>
            setFileAction((current) => ({ n: (current?.n ?? 0) + 1, request })),
        }
      : undefined
  const [shownRun, setShownRun] = useState<{ id: string; n: number } | null>(null)
  const [detail, setDetail] = useState<{ agentId: string; runId: string } | null>(null)
  const closeDetail = useCallback(() => setDetail(null), [])
  const reopenDetail = useCallback(
    (value: { agentId: string; runId: string }) => setDetail(value),
    [],
  )
  useHistoryStep(
    '__agentRunDetail',
    !agentPanel.docked && agentPanel.open && detail !== null,
    closeDetail,
    reopenDetail,
    detail ?? undefined,
  )
  useEffect(() => {
    setShownRun((current) =>
      !search.run ? null : current?.id === search.run ? current : { id: search.run, n: 0 },
    )
  }, [search.run])
  const openRunDetails = (runId: string) => {
    if (!openAgent) return
    if (search.run === runId) setSearch({ run: undefined })
    setDetail({ agentId: openAgent.id, runId })
    agentPanel.set(true)
  }
  useRailHold(openAgent !== null && !nextLook)
  useRailAgentCount(agents ? agents.length : null)

  const [topicsVersion, setTopicsVersion] = useState(0)
  const [topicsOn] = useState(() => document.getElementById('rail-agents')?.dataset.topics === '1')
  const listTopics = useQuery({
    queryKey: ['agent-topics-list', openAgent?.id ?? null],
    queryFn: () => conversationApi.topics(openAgent?.id ?? ''),
    enabled: topicsOn && openAgent !== null && paintGate,
    retry: retryWhileServerIsAway,
  })
  useEffect(() => {
    if (!topicsOn) return
    const refresh = () => {
      void queryClient.invalidateQueries({ queryKey: ['agent-topics-list'] })
      void queryClient.invalidateQueries({ queryKey: ['agent-topics-done'] })
    }
    document.addEventListener('agnes:agent-conversations-updated', refresh)
    return () => document.removeEventListener('agnes:agent-conversations-updated', refresh)
  }, [topicsOn, queryClient])
  const openTopicId =
    search.session && listTopics.data?.some((t) => t.session_id === search.session)
      ? search.session
      : null
  const topicChanged = () => {
    setTopicsVersion((v) => v + 1)
    void queryClient.invalidateQueries({ queryKey: ['agent-topics-list'] })
    void queryClient.invalidateQueries({ queryKey: ['agent-topics-done'] })
    ;(window as unknown as { railAgents?: { reload: () => unknown } }).railAgents?.reload()
  }
  const updateTopic = async (
    sessionId: string,
    body: { closed?: boolean; title?: string },
    failed: string,
  ) => {
    try {
      await conversationApi.updateTopic(sessionId, body)
      topicChanged()
    } catch (err) {
      const code =
        err instanceof ApiError ? (err.detail as { code?: string } | undefined)?.code : undefined
      toast(
        code === 'turn_running'
          ? 'The agent is still answering in this topic. Try again when the answer is done.'
          : failed,
        'error',
      )
    }
  }
  const topicActions = {
    onRename: async (topic: TopicItem) => {
      const prompt = (
        window as unknown as {
          promptModal?: (o: Record<string, string>) => Promise<string | null>
        }
      ).promptModal
      if (typeof prompt !== 'function') return
      const next = (
        await prompt({
          title: 'Rename topic',
          defaultValue: topic.title ?? '',
          placeholder: 'Topic title',
          confirmText: 'Rename',
        })
      )?.trim()
      if (!next || next === topic.title) return
      await updateTopic(
        topic.session_id,
        { title: next },
        'The topic could not be renamed. Try again.',
      )
    },
    onDone: (topic: TopicItem) =>
      void updateTopic(
        topic.session_id,
        { closed: true },
        'The topic could not be marked done. Try again.',
      ),
    onReopen: (topic: TopicItem) =>
      void updateTopic(
        topic.session_id,
        { closed: false },
        'The topic could not be reopened. Try again.',
      ),
  }
  useRailOpensHere((agentId, topic) => {
    if (topic && topicsOn)
      queryClient.setQueryData<TopicItem[]>(['agent-topics-list', agentId], (old) =>
        old?.some((t) => t.session_id === topic.session_id)
          ? old
          : [
              {
                kind: 'topic',
                unread: false,
                closed_at: null,
                message_count: 0,
                title: null,
                ...topic,
              },
              ...(old ?? []),
            ],
      )
    void navigate({
      search: (s) => ({
        ...s,
        open: agentId,
        session: topic?.session_id,
        run: undefined,
        schedule: undefined,
      }),
    })
  })
  const openTopicInList = (sessionId: string) => {
    if (!openAgent) return
    void navigate({
      search: (s) => ({ ...s, open: openAgent.id, session: sessionId, run: undefined }),
    })
  }

  const listState = index.isPending ? 'loading' : index.isError ? 'failed' : 'ready'
  const schedulesState = ownerSchedules.isPending
    ? 'loading'
    : ownerSchedules.isError
      ? 'failed'
      : 'ready'
  const listOrder = useMemo(
    () =>
      simpleList
        ? simpleRows.filter(
            (a) =>
              (agnesHere || !a.is_default) &&
              (a.is_default || matchesAllTerms(searchText(a, brand), search.q ?? '')),
          )
        : view === 'scheduled'
          ? [...nextRuns.active.map((item) => item.agent), ...nextRuns.paused]
          : groups
            ? groups.flatMap((g) => g.rows)
            : arranged,
    [simpleList, simpleRows, agnesHere, brand, search.q, view, nextRuns, groups, arranged],
  )
  const listEmpty =
    listState !== 'ready' ||
    agnesPending ||
    (simpleList
      ? listOrder.length === 0
      : view === 'scheduled'
        ? schedulesState !== 'ready' || nextRuns.active.length + nextRuns.paused.length === 0
        : arranged.length === 0)
  const listHeld =
    listState === 'loading' ||
    (listState === 'ready' && simpleList && (agnesPending || ownerSchedules.isPending))
  const landingOn =
    !narrow &&
    !listHeld &&
    view !== 'templates' &&
    !badLink &&
    !listEmpty &&
    !search.open &&
    !search.schedule &&
    !search.drawer &&
    !search.tpl &&
    !search.section
  useEffect(() => {
    if (!landingOn || landingHeld.current) return
    const target = landingAgent(view, listOrder, readLastOpen(userId))
    if (!target) return
    void navigate({ search: (s) => ({ ...s, open: target.id }), replace: true })
  }, [landingOn, view, listOrder, userId, navigate])
  const openedId = openAgent?.id
  useEffect(() => {
    if (openedId) rememberLastOpen(userId, openedId)
  }, [openedId, userId])
  const chatNotice =
    index.data && !index.data.can_chat
      ? index.data.chat_enabled
        ? 'You can build agents here, but not chat with them yet. Ask an admin for chat access.'
        : 'Web chat is off on this instance, so agents can be built but not chatted with here.'
      : null
  const adminHint =
    !simpleList && Boolean(index.data?.is_admin) && !adminHintHidden && (agents ?? []).length > 0
  const notices =
    adminHint || chatNotice ? (
      <>
        {adminHint ? (
          <Note
            tone="neutral"
            dismissLabel="Hide this hint"
            onDismiss={() => {
              writeFlag(adminHintKey)
              setAdminHintHidden(true)
            }}
          >
            You're an admin. Every agent on this instance is in{' '}
            <AppLink href="/admin/agents">Admin → Agents</AppLink>.
          </Note>
        ) : null}
        {chatNotice ? <Note tone="neutral">{chatNotice}</Note> : null}
      </>
    ) : null

  const noAgents = listState === 'ready' && (agents ?? []).length === 0
  const noOwnAgents =
    view === 'all' &&
    selection.owner?.length === 1 &&
    selection.owner[0] === OWNER_MINE &&
    listState === 'ready' &&
    !search.q?.trim() &&
    (agents ?? []).every(isRecipient)
  const welcome = (variant: 'page' | 'pane') => (
    <AgentsWelcome
      brand={brand}
      templates={templateList}
      groups={templateSections.map((section) => ({
        key: section.key,
        title: sectionTitle(section.key, brand),
        templates: section.templates,
      }))}
      variant={variant}
      templateHref={templateHref}
      onAllTemplates={() =>
        variant === 'page' && !galleryTemplates ? setView('templates') : openGallery()
      }
      start={
        oneClick
          ? {
              describe: (brief) => void navigate({ search: (s) => ({ ...s, brief }) }),
              blank: () => createNow.mutate(),
              useTemplate: (t) => fromTemplate.mutate(t),
              busy: createNow.isPending || fromTemplate.isPending,
            }
          : undefined
      }
    />
  )

  const templatesView = view === 'templates'
  const categoryOrder = useMemo(() => templateQuery.data?.categories ?? [], [templateQuery.data])
  const templateSelection: FacetSelection = useMemo(
    () => ({ [TEMPLATE_CATEGORY]: search.category ? search.category.split(',') : [] }),
    [search.category],
  )
  const pickedCategories = pickedCategory(templateSelection)
  const visibleTemplates = useMemo(
    () => shownSections(templateSections, search.q ?? '', pickedCategories),
    [templateSections, search.q, pickedCategories],
  )
  const templateId =
    search.tpl ?? (narrow ? undefined : (visibleTemplates[0]?.templates[0]?.id ?? undefined))
  const openTemplateItem = templateList.find((t) => t.id === templateId)
  const facets = useMemo(
    () => templateFacets(categoriesIn(templateSections, categoryOrder)),
    [templateSections, categoryOrder],
  )
  const templatesBody = (
    <TemplatesList
      sections={templateSections}
      state={templateQuery.isPending ? 'loading' : templateQuery.isError ? 'failed' : 'ready'}
      onRetry={() => void templateQuery.refetch()}
      brand={brand}
      term={search.q ?? ''}
      categories={pickedCategories}
      openId={templateId}
      onOpen={(template) => void navigate({ search: (s) => ({ ...s, tpl: template.id }) })}
      onClearSearch={() => setSearch({ q: undefined, category: undefined })}
    />
  )
  const invalidateTemplates = () => queryClient.invalidateQueries({ queryKey: ['agent-templates'] })
  const editTemplate = useMutation({
    mutationFn: ({ id, draft }: { id: string; draft: Partial<TemplateDraft> }) =>
      client.editTemplate(id, draft),
    onSuccess: async (updated) => {
      setEditingTemplate(null)
      await invalidateTemplates()
      toast(
        updated.pending_review
          ? 'Template saved. People get the new version once it’s checked.'
          : 'Template saved.',
        'success',
      )
      restoreFocus()
    },
  })
  const ownAgents = useMemo(
    () =>
      (index.data?.agents ?? [])
        .filter((a) => !a.is_default && a.mine && a.ownership.kind === 'mine')
        .map((a) => ({ value: a.id, label: a.name || 'Untitled agent' })),
    [index.data],
  )
  const refreshTemplate = useMutation({
    mutationFn: ({ template, agentId }: { template: AgentTemplateDetail; agentId?: string }) =>
      client.updateTemplateFromAgent(template.id, agentId),
    onSuccess: async (updated) => {
      setRefreshingTemplate(null)
      await invalidateTemplates()
      toast(
        updated.pending_review
          ? 'Updated from the agent. People get the new version once it’s checked.'
          : `Updated from “${updated.source_agent_name ?? 'the agent'}”.`,
        'success',
      )
      restoreFocus()
    },
    onError: (e: Error) => {
      setRefreshingTemplate(null)
      toast(saveTemplateProblem(e).text, 'error')
    },
  })
  const removeTemplate = useMutation({
    mutationFn: (template: AgentTemplateDetail) => client.deleteTemplate(template.id),
    onSuccess: async (_, template) => {
      setDeletingTemplate(null)
      if (picked === template.id) setPicked(null)
      if (search.tpl === template.id)
        void navigate({ search: (s) => ({ ...s, tpl: undefined }), replace: true })
      await invalidateTemplates()
      toast(`Deleted “${template.name}”.`, 'success')
      window.setTimeout(
        () => document.querySelector<HTMLElement>('[data-template-row]')?.focus(),
        0,
      )
    },
    onError: (e: Error) => toast('Could not delete the template: ' + humanError(e), 'error'),
  })
  const templatePane = templateId ? (
    <TemplateDetail
      key={templateId}
      templateId={templateId}
      fallback={openTemplateItem}
      client={client}
      brand={brand}
      fullScreen={narrow}
      onClose={() => void navigate({ search: (s) => ({ ...s, tpl: undefined }), replace: true })}
      onShare={(t) => {
        rememberFocus()
        setSharingTemplate({ id: t.id, name: t.name })
      }}
      onEdit={(t) => {
        rememberFocus()
        editTemplate.reset()
        setEditingTemplate(t)
      }}
      onUpdateFromAgent={
        retiredBuilder
          ? undefined
          : (t) => {
              rememberFocus()
              setRefreshingTemplate(t)
            }
      }
      updating={refreshTemplate.isPending}
      canChooseAgent={ownAgents.length > 0}
      onDelete={(t) => {
        rememberFocus()
        setDeletingTemplate(t)
      }}
      onUse={oneClick ? (t) => fromTemplate.mutate(t) : undefined}
      using={fromTemplate.isPending}
    />
  ) : null

  const list = simpleList ? (
    <SimpleAgentsList
      brand={brand}
      agnes={defaultAgent}
      agents={simpleRows.filter((a) => !a.is_default)}
      openId={openAgent?.id ?? openId}
      state={listHeld ? 'loading' : listState}
      notices={notices}
      term={search.q ?? ''}
      onTerm={(q) => setSearch({ q: q || undefined })}
      menuFor={simpleMenuFor}
      stateFor={(agent) => rowState(agent, byAgent.get(agent.id))}
      onRetry={() => void index.refetch()}
      onNew={startNew}
      onOpen={(agent) => {
        if (agent.is_default && conversations === false) {
          window.location.assign('/chat')
          return
        }
        openAgentById(agent.id)
      }}
      onRename={(agent, name) => rename.mutate({ agent, name })}
      renamingId={renamingId}
      onRenameDone={() => setRenamingId(null)}
      shared={{
        total: sharedAgents.length,
        listed: sharedAgents.filter((a) => a.listed !== false).length,
      }}
      onShared={() => setSharedOpen(true)}
    />
  ) : (
    <AgentsList
      brand={brand}
      rows={rows}
      visible={visible}
      arranged={arranged}
      groups={groups}
      scheduledAgents={nextRuns}
      openId={openId}
      view={view}
      onView={setView}
      needsYou={needsYouCount}
      notices={notices}
      state={listState}
      schedulesState={schedulesState}
      onRetry={() => void index.refetch()}
      onRetrySchedules={() => void ownerSchedules.refetch()}
      term={search.q ?? ''}
      onTerm={(q) => setSearch({ q: q || undefined })}
      selection={selection}
      onSelection={setSelection}
      grouping={grouping}
      onGrouping={setGrouping}
      ordering={ordering}
      onOrdering={setOrdering}
      showDrafts={showDrafts}
      onShowDrafts={setShowDrafts}
      onResetDisplay={() => setSearch({ group: undefined, order: undefined, drafts: undefined })}
      onNew={() => void startNew()}
      canChat={canChat}
      onOpen={(agent) =>
        void navigate({
          search: (s) => ({
            ...s,
            open: agent.id,
            session: undefined,
            run: undefined,
            schedule: undefined,
          }),
        })
      }
      mainOpen={openTopicId === null}
      under={(agent) =>
        topicsOn && openAgent && agent.id === openAgent.id && listTopics.isSuccess ? (
          <TopicTree
            agentId={agent.id}
            agentName={agent.name}
            topics={listTopics.data}
            sessionId={search.session ?? null}
            onOpen={openTopicInList}
            actions={topicActions}
            onNew={() =>
              void startTopic(agent.id, (created) => {
                queryClient.setQueryData<TopicItem[]>(['agent-topics-list', agent.id], (old) => [
                  created,
                  ...(old ?? []),
                ])
                openTopicInList(created.session_id)
                void listTopics.refetch()
              })
            }
          />
        ) : null
      }
      templatesBody={templatesBody}
      templateFilter={{
        facets,
        rows: templateList,
        selection: templateSelection,
        onChange: (next) =>
          setSearch({
            category: pickedCategory(next).length ? pickedCategory(next).join(',') : undefined,
            tpl: undefined,
          }),
      }}
      emptyMine={
        noOwnAgents ? (
          narrow ? (
            welcome('pane')
          ) : (
            <StateView state="empty" message="Agents you build show up here." />
          )
        ) : undefined
      }
      onClearSearch={() =>
        setSearch(
          search.q?.trim()
            ? { q: undefined }
            : { status: undefined, view: undefined, owner: undefined },
        )
      }
    />
  )

  const pane = openAgent ? (
    search.schedule || search.drawer ? (
      <AgentDetail
        key={openAgent.id}
        agent={openAgent}
        brand={brand}
        client={client}
        canChat={canChat}
        isAdmin={index.data?.is_admin ?? false}
        schedules={schedulesByAgent.get(openAgent.id) ?? []}
        schedulesLoading={ownerSchedules.isPending}
        scheduleClient={scheduleClient}
        onSchedulesChanged={() => {
          badgeTouched.current = true
          void queryClient.invalidateQueries({ queryKey: SCHEDULES_KEY })
          void queryClient.invalidateQueries({ queryKey: QUERY_KEY })
          void queryClient.invalidateQueries({ queryKey: ['agent-runs', openAgent.slug ?? ''] })
        }}
        focusSchedule={search.schedule}
        scrollToSchedules={view === 'scheduled'}
        fullScreen={narrow}
        onClose={close}
        connectionMarks={connectionMarks}
        onShare={
          openAgent.mine && openAgent.ownership.kind === 'mine' && !openAgent.personal_agent
            ? () => openShare(openAgent)
            : undefined
        }
        menuItems={menuFor(openAgent)}
        isHandled={isHandled}
        drawerStep={Boolean(search.drawer)}
        onDrawerStep={onDrawerStep}
        onMarkHandled={acks.mark}
      />
    ) : agentStatus(openAgent).key === 'paused' ? (
      <UnavailableAgentPane
        key={openAgent.id}
        agent={openAgent}
        brand={brand}
        isAdmin={index.data?.is_admin ?? false}
        fullScreen={narrow}
        onClose={close}
        onDuplicate={isRecipient(openAgent) ? () => duplicate.mutate(openAgent) : undefined}
        duplicating={duplicate.isPending}
      />
    ) : (
      <ConversationPane
        api={api}
        bootstrap={bootstrap}
        agentId={openAgent.id}
        agentName={agentDisplayName(openAgent, brand)}
        chatOff={!canChat}
        keepsConversation={(next) => keepsConversation(next, index.data?.agents)}
        agentAliases={[search.open, openAgent.slug].filter((v): v is string => Boolean(v))}
        sessionId={search.session}
        mainSessionId={mainSessions.get(openAgent.id)}
        onAgentCreated={() => void queryClient.invalidateQueries({ queryKey: QUERY_KEY })}
        onAgentDeleted={(agentId) => {
          const gone = index.data?.agents.find((a) => a.id === agentId)
          deletedIds.current.add(agentId)
          if (agentId === openAgent.id) {
            void navigate({
              search: (s) => ({ ...s, open: undefined, session: undefined, run: undefined }),
              replace: true,
            })
          }
          void queryClient.invalidateQueries({ queryKey: QUERY_KEY })
          toast(gone ? `Deleted “${gone.name}”.` : 'Deleted the agent.', 'success')
        }}
        context={{
          agent: openAgent,
          schedules: schedulesByAgent.get(openAgent.id) ?? NO_SCHEDULES,
          scheduleHint: openScheduleHint ?? null,
          topicsVersion,
          schedulesReady: !ownerSchedules.isPending || openScheduleHint !== undefined,
        }}
        coldStart={!historyPainted}
        onHistoryPainted={onHistoryPainted}
        onRevealed={onRevealed}
        question={search.ask ?? search.brief}
        fullScreen={narrow}
        panelOpen={agentPanel.open}
        onPanel={agentPanel.set}
        onClose={close}
        show={shownRun}
        onRunDetails={openRunDetails}
        onArtifacts={(conversation) =>
          setShownConversation({ ...conversation, agentId: openAgent.id })
        }
        fileAction={fileAction}
        connectionPick={connectionPick}
        onConnectionAvailable={(available) =>
          setConnectable((current) =>
            current.get(openAgent.id) === available
              ? current
              : new Map(current).set(openAgent.id, available),
          )
        }
        onConnectionsChanged={() =>
          void queryClient.invalidateQueries({ queryKey: agentReachKey(openAgent.id) })
        }
        onSession={(sessionId, pinned, picked) => {
          setReported({ agentId: openAgent.id, sessionId })
          const inUrl = pinned ? (sessionId ?? undefined) : undefined
          if (inUrl !== search.session)
            void navigate({
              search: (s) => ({ ...s, session: inUrl }),
              replace: !picked && (search.session === undefined || search.session === sessionId),
            })
        }}
        onSaveTemplate={
          openAgent.mine && openAgent.ownership.kind === 'mine'
            ? () => openSaveTemplate(openAgent)
            : undefined
        }
        onChangeLook={canChangeLook(openAgent) ? () => openLook(openAgent) : undefined}
        onShare={
          openAgent.mine && openAgent.ownership.kind === 'mine' && !openAgent.personal_agent
            ? () => openShare(openAgent)
            : undefined
        }
        onDuplicate={() => duplicate.mutate(openAgent)}
        onDelete={
          openAgent.deletable && openAgent.ownership.kind === 'mine'
            ? () => openDelete(openAgent)
            : undefined
        }
        onListing={
          listable && isRecipient(openAgent)
            ? () => toggleListed(openAgent, openAgent.listed === false)
            : undefined
        }
        onSchedulesChanged={() => {
          void queryClient.invalidateQueries({ queryKey: SCHEDULES_KEY })
          void queryClient.invalidateQueries({ queryKey: QUERY_KEY })
          void refreshAbout(queryClient, openAgent.id)
        }}
        onMarkHandled={acks.mark}
      />
    )
  ) : !search.open && !narrow && !templatesView && (listHeld || landingOn) ? (
    <div className="agent-detail agents-conversation" data-pane="conversation">
      <ConversationSkeleton meta={headerMetaFor(null)} />
    </div>
  ) : search.open &&
    index.isPending &&
    bootstrap.user.can_chat === true &&
    !search.schedule &&
    !search.drawer &&
    !templatesView ? (
    <ConversationPane
      api={api}
      bootstrap={bootstrap}
      agentId={search.open}
      agentName=""
      onHistoryPainted={onHistoryPainted}
      onRevealed={onRevealed}
      coldStart={!historyPainted}
      sessionId={search.session}
      question={search.ask ?? search.brief}
      fullScreen={narrow}
      panelOpen={agentPanel.open}
      onPanel={agentPanel.set}
      onClose={close}
    />
  ) : null

  const conversationOpen =
    openAgent !== null &&
    !search.schedule &&
    !search.drawer &&
    !templatesView &&
    agentStatus(openAgent).key !== 'paused'
  const addConnection =
    conversationOpen &&
    bootstrap.user.can_chat === true &&
    (connectable.get(openAgent.id) ?? true) &&
    connectionMarks &&
    canAddConnection(openAgent)
      ? () => {
          setConnectionPick((n) => n + 1)
          if (!agentPanel.docked) agentPanel.set(false)
        }
      : undefined
  const panel = (placement: 'docked' | 'overlay') =>
    openAgent && paintGate ? (
      <CompactAgentPanel
        key={openAgent.id}
        agent={openAgent}
        brand={brand}
        schedules={schedulesByAgent.get(openAgent.id) ?? []}
        schedulesRunsAvailable={ownerSchedules.data?.runs_available ?? false}
        schedulesReady={!ownerSchedules.isPending}
        scheduleClient={scheduleClient}
        onSchedulesChanged={() => {
          void queryClient.invalidateQueries({ queryKey: SCHEDULES_KEY })
          void queryClient.invalidateQueries({ queryKey: QUERY_KEY })
        }}
        client={client}
        panelApi={panelApi}
        sessionId={panelSession}
        conversation={panelConversation}
        open={agentPanel.open}
        placement={placement}
        onClose={() => agentPanel.set(false)}
        detailRunId={detail?.agentId === openAgent.id ? detail.runId : null}
        onDetailRun={(id) => setDetail(id ? { agentId: openAgent.id, runId: id } : null)}
        onAddConnection={addConnection}
        connectionMarks={connectionMarks}
      />
    ) : null

  const asideClass = 'agents-pane__aside agents-pane__aside--compact'
  const panelPending =
    agentPanel.docked &&
    !templatesView &&
    !search.schedule &&
    !search.drawer &&
    (openAgent === null || !paintGate) &&
    (listHeld || landingOn || (Boolean(search.open) && index.isPending))
  const dockedPanel =
    conversationOpen && agentPanel.docked ? (
      <div className={asideClass}>{panel('docked') ?? <PanelSkeleton />}</div>
    ) : panelPending ? (
      <div className={asideClass}>
        <PanelSkeleton />
      </div>
    ) : undefined

  return (
    <>
      {noAgents && !templatesView && !simpleList ? (
        <div className="agents-welcome-page">
          {notices ? <div className="agents-welcome-page__notices">{notices}</div> : null}
          {welcome('page')}
        </div>
      ) : (
        <SplitView
          resizableAside={false}
          listWidth={simpleList ? 'narrow' : undefined}
          list={list}
          pane={
            templatesView
              ? search.tpl || !narrow
                ? templatePane
                : null
              : search.open || scheduleAgent || !narrow
                ? pane
                : null
          }
          aside={templatesView ? undefined : dockedPanel}
          asideOpen={agentPanel.open}
          empty={
            templatesView ? (
              <PickTemplate />
            ) : noOwnAgents ? (
              welcome('pane')
            ) : listEmpty ? null : badLink ? (
              <StateView state="not_found" size="page" title="Agent not found" message={BAD_LINK} />
            ) : (
              <PickAgent />
            )
          }
        />
      )}
      {conversationOpen && openAgent && !agentPanel.docked ? panel('overlay') : null}
      {lookDialog}
      {defaultAgent ? (
        <DefaultRunDrawer
          agent={defaultAgent}
          runId={defaultRunId}
          brand={brand}
          client={client}
          scheduleClient={scheduleClient}
          schedules={schedulesByAgent.get(defaultAgent.id) ?? []}
          isAdmin={Boolean(index.data?.is_admin)}
          onChanged={() => {
            void queryClient.invalidateQueries({ queryKey: SCHEDULES_KEY })
          }}
          onClose={close}
        />
      ) : null}
      <SaveTemplateDialog
        open={templating !== null}
        agentName={templating?.name ?? ''}
        takenNames={templateList.map((t) => t.name)}
        agentRole={templating?.role ?? ''}
        editHref={templating ? settingsHref(templating) : '/agents'}
        busy={saveTemplate.isPending}
        problem={saveTemplate.error ? saveTemplateProblem(saveTemplate.error) : null}
        onCancel={() => {
          setTemplating(null)
          restoreFocus()
        }}
        onSave={(draft) => templating && saveTemplate.mutate({ agent: templating, draft })}
      />
      {sharingTemplate ? (
        <ShareDialog
          api={api}
          request={{
            resourceType: 'store_entity',
            resourceId: sharingTemplate.id,
            title: sharingTemplate.name,
            isAdmin: index.data?.is_admin ?? false,
            usable: true,
            approvalRequired: templateQuery.data?.approvalRequired ?? false,
            note: 'Members can start their own agent from it. Their agents don’t change when you edit the template.',
          }}
          onClose={() => {
            setSharingTemplate(null)
            restoreFocus()
          }}
          onSaved={() => {
            void queryClient.invalidateQueries({ queryKey: ['agent-templates'] })
            setSharingTemplate(null)
            restoreFocus()
          }}
          onDeclinesSeen={() => {
            void queryClient.invalidateQueries({ queryKey: ['agent-templates'] })
          }}
        />
      ) : null}
      {sharing ? (
        <ShareDialog
          api={api}
          request={{
            resourceType: 'agent',
            resourceId: sharing.id,
            title: sharing.name,
            approvalRequired: sharing.sharing?.approval_required ?? true,
            draft: sharing.status !== 'ready',
            isAdmin: index.data?.is_admin ?? false,
          }}
          onClose={() => {
            setSharing(null)
            restoreFocus()
          }}
          onSaved={() => {
            void queryClient.invalidateQueries({ queryKey: QUERY_KEY })
            setSharing(null)
            restoreFocus()
          }}
          onDeclinesSeen={() => void queryClient.invalidateQueries({ queryKey: QUERY_KEY })}
          onMarkedReady={() => void queryClient.invalidateQueries({ queryKey: QUERY_KEY })}
        />
      ) : null}
      <ConfirmAction
        open={deleting !== null}
        title={deleting ? `Delete “${deleting.name}”?` : ''}
        body={
          deleting ? (
            <>
              {deleting.sharing && deleting.sharing.groups.length > 0
                ? `${deleting.sharing.groups.join(', ')} will lose access. `
                : ''}
              {deleting.sharing && deleting.sharing.pending.length > 0
                ? 'Pending requests are withdrawn. '
                : ''}
              {deleting.counts.schedules > 0
                ? `${deleting.counts.schedules === 1 ? 'Its schedule stops' : `Its ${deleting.counts.schedules} schedules stop`}. `
                : ''}
              Past chats stay in your history. This can't be undone.
            </>
          ) : null
        }
        confirmLabel="Delete"
        busyLabel="Deleting…"
        busy={remove.isPending}
        tone="danger"
        onCancel={() => {
          setDeleting(null)
          restoreFocus()
        }}
        onConfirm={() => deleting && remove.mutate(deleting)}
      />
      <SharedAgentsDialog
        key={sharedOpen ? 'open' : 'closed'}
        open={sharedOpen}
        brand={brand}
        agents={sharedAgents}
        error={listingError}
        onToggle={toggleListed}
        onOpen={(agent) => {
          setSharedOpen(false)
          setListingError(undefined)
          openAgentById(agent.id)
        }}
        onDismiss={() => {
          setSharedOpen(false)
          setListingError(undefined)
        }}
      />
      <NewAgentDialog
        open={naming}
        busy={create.isPending}
        problem={
          create.error ? 'The agent could not be created: ' + humanError(create.error) : null
        }
        onCancel={() => {
          setNaming(false)
          create.reset()
        }}
        onCreate={(name) => create.mutate(name)}
      />
      <NewAgentGallery
        open={picking}
        brand={brand}
        client={client}
        sections={templateSections}
        state={templateQuery.isPending ? 'loading' : templateQuery.isError ? 'failed' : 'ready'}
        onRetry={() => void templateQuery.refetch()}
        value={picked}
        onChange={setPicked}
        onUseTemplate={retiredBuilder ? (t) => fromTemplate.mutate(t) : undefined}
        using={fromTemplate.isPending}
        onCancel={() => setPicking(false)}
        onBrowse={() => {
          setPicking(false)
          setBadLink(false)
          landingHeld.current = false
          void navigate({
            search: (s) => ({
              ...s,
              view: 'templates',
              tpl: picked ?? undefined,
              open: undefined,
              schedule: undefined,
              drawer: undefined,
            }),
          })
        }}
        narrow={narrow}
        all={galleryTemplates}
        linked={linkedPick && picked === linkedPick ? linkedPickDetail.data : undefined}
        categoryOrder={categoryOrder}
        owner={
          galleryTemplates
            ? {
                onShare: (t) => {
                  rememberFocus()
                  setSharingTemplate({ id: t.id, name: t.name })
                },
                onEdit: (t) => {
                  rememberFocus()
                  editTemplate.reset()
                  setEditingTemplate(t)
                },
                onUpdateFromAgent: retiredBuilder
                  ? undefined
                  : (t) => {
                      rememberFocus()
                      setRefreshingTemplate(t)
                    },
                onDelete: (t) => {
                  rememberFocus()
                  setDeletingTemplate(t)
                },
                updating: refreshTemplate.isPending,
                canChooseAgent: ownAgents.length > 0,
              }
            : undefined
        }
      />
      <EditTemplateDialog
        open={editingTemplate !== null}
        initial={editingTemplate ? draftOf(editingTemplate) : null}
        categories={categoryOrder}
        busy={editTemplate.isPending}
        problem={editTemplate.error ? editTemplateProblem(editTemplate.error) : null}
        onCancel={() => {
          setEditingTemplate(null)
          restoreFocus()
        }}
        onSave={(draft) =>
          editingTemplate && editTemplate.mutate({ id: editingTemplate.id, draft })
        }
      />
      <UpdateFromAgentDialog
        template={refreshingTemplate}
        agents={ownAgents}
        busy={refreshTemplate.isPending}
        onCancel={() => {
          setRefreshingTemplate(null)
          restoreFocus()
        }}
        onConfirm={(template, agentId) => refreshTemplate.mutate({ template, agentId })}
      />
      <ConfirmAction
        open={deletingTemplate !== null}
        title={deletingTemplate ? `Delete “${deletingTemplate.name}”?` : ''}
        body={deletingTemplate ? deleteTemplateBody(deletingTemplate.used_count) : ''}
        confirmLabel="Delete"
        busyLabel="Deleting…"
        busy={removeTemplate.isPending}
        tone="danger"
        onCancel={() => {
          setDeletingTemplate(null)
          restoreFocus()
        }}
        onConfirm={() => deletingTemplate && removeTemplate.mutate(deletingTemplate)}
      />
    </>
  )
}
