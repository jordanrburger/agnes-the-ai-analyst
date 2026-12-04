import { Button, ButtonInline } from '@keboola/design'
import { ChevronLeftIcon, MessageSquare, SquareArrowOutUpRight } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useBlocker, useRouter, useRouterState } from '@tanstack/react-router'
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import {
  AppLink,
  ArtifactFrame,
  AskAgnesButton,
  copyText,
  copyTitledLink,
  ConfirmAction,
  Note,
  StateView,
  useNarrow,
  type ViewerPageProps,
  type ViewerPanel,
} from '../../patterns'
import { IconButton } from '../../patterns/IconButton'
import { toast } from '../../patterns/toast'
import { settleFrame, useAfterFrame } from '../../afterFrame'
import { earlyFrame } from '../../artifactOpen'
import {
  adoptEarlyFrame,
  matchEarlyFrame,
  spareEarlySrc,
  takeEarlierRead,
  takeSnapshot,
} from './earlyFrame'
import { accessRequestHref, embedSrc, pageFrameKey, readingFrameKey } from './embed'
import { useMotionEnv } from '../../patterns/motion/motionEnv'
import { GuestsDialog } from './GuestsDialog'
import { READING_FRAME_SANDBOX, readerOrigin } from './frames'
import { artifactEmbedsOn } from '../artifact-embeds/artifactEmbedsOn'
import { EmbedPlayerDialog } from '../artifact-embeds/EmbedPlayerDialog'
import { useEmbedPlayer } from '../artifact-embeds/useEmbedPlayer'
import { baseline, readSeen, whatChanged, writeSeen, type Seen } from '../artifact-reading/model'
import { WatchChannelDialog } from '../artifacts-filters/WatchChannelDialog'
import { ShareDialog } from '../share-dialog/ShareDialog'
import { AccessExtras } from '../artifact-detail/AccessExtras'
import { ACCESS_REQUEST_CLOSED } from '../artifact-access/api'
import { ShareRequests } from '../artifact-detail/ShareRequests'
import { useRecordOpen } from '../artifact-detail/recentlyOpened'
import { TransferDialog } from '../ownership-transfer/TransferDialog'
import { viewerApi, VIEWER_KEYS, type ArtifactView, type VersionRow } from './api'
import { NoticeSlot, bannerItems } from './banners'
import { useVersionBannerShut } from './versionBannerShut'
import { CommentComposer, CommentsBody, commentsQuery, useComments } from './CommentsPanel'
import { CompareView, versionLink } from './VersionsPanel'
import { SHEET_TARGETS, SettingsSheet } from './settings/SettingsSheet'
import { DecisionsBody } from './DecisionsPanel'
import {
  EditTool,
  editToolShown,
  editHref,
  Lead,
  editLabel,
  Marks,
  onlyOwnerCanOpen,
  ShareButton,
  VersionChip,
  versionWhen,
  at,
  readerHides,
  viewerGuestsEnabled,
  viewerMenu,
} from './bar'
import {
  ConfirmDialog,
  PassageLinkDialog,
  TextDialog,
  type ConfirmKind,
  type ViewerDialog,
} from './dialogs'
import { editorApi, KEYS as EDITOR_KEYS } from '../artifact-editor/api'
import {
  embedsInViewer,
  type EditorCaret,
  type EditorHandle,
  type EmbedCopy,
} from '../artifact-editor/host'
import { changesPage, useAgnesHold, type AgnesHoldLink } from '../artifact-editor/agnesHold'
import type { SaveStatus } from '../artifact-editor/autosave'
import { statusWord } from '../artifact-editor/TopBar'
import { isQuickPrompt, QUICK_PROMPTS } from '../agnes-panel/quick'
import { useTypedEdits } from './typedEdits'
import { changedPages, draftKey } from '../artifact-editor/pages'
import { artifactDetailApi, KEYS as DETAIL_KEYS } from '../artifact-detail/api'
import { artifactStatusOn, validUntilDate } from '../artifact-detail/settings'
import { Contents, pagesQuery, useSpaceTrail, type SpaceSearch } from './contents'
import { SpaceHome, useSpaceHome } from './spaceHome'
import { clearLocal, recordKey } from '../artifact-editor/localStore'
import { humanError } from '../../api/errorMessages'
import { reportContentScroll } from '../../chrome/hideOnScroll'
import {
  holdRestore,
  keepsRestore,
  readScroll,
  writeScroll,
  type RestoreHold,
  type ScrollPlace,
} from './scrollMemory'
import {
  arrivalVersion,
  documentHash,
  passageLink,
  sectionHash,
  hasArrival,
  readArrival,
  utmTags,
  linkLanguage,
  withLanguage,
  withVersion,
  withoutArrival,
} from './arrival'
import { BrainArtifactMark } from '../artifact-brain/BrainArtifactMark'
import { useRemoveFromBrain } from '../artifact-brain/useRemoveFromBrain'
import { detailTarget } from '../artifact-brain/types'
import { useMarkFinal } from '../artifact-brain/useMarkFinal'
import { useArtifactSave } from './settings/autosave'
import { ApiError } from '../../api/errors'
import {
  frameMessage,
  framePassage,
  navigateRequest,
  openHref,
  openRequest,
  bpReport,
  parseBpEdge,
  parseBpMarks,
  samePageLink,
  postToFrame as sendToFrame,
  requestId,
  slideOf,
  SECTION_RE,
  spaceTrailFor,
  translatedOf,
  userActivation,
  type BpMark,
  type BpSentence,
  type NavigateRequest,
} from './bridge'
import type { DataProgress, DataStatus } from './liveData'
import { DataMark, heldItems, liveItems, useLiveData } from './liveDataView'
import { usePreparedNumbers } from '../prepared-numbers/viewer'
import { useOfferDecision } from '../ownership-transfer/useOfferDecision'
import { useRailHold } from '../agents-list/useRailHold'
import { offerItems } from './offer'
import { WithShareOwnership } from '../share-dialog/useShareOwnership'
import type { NoteItem } from '../../patterns'
import { ReadingNow, cursorItems, usePresence } from './presence'
import { usePageScroll } from './usePageScroll'
import {
  AGNES_PANEL,
  agnesWasOpen,
  lastTurnId,
  rememberAgnesOpen,
  useAgnesOutcomes,
  useAgnesPanel,
  useFocusBackToAgnes,
  type AgnesPassage,
} from '../agnes-panel/panel'
import type { AskAnswer } from '../ask-dock/useAskThread'
import { ChangePill, LeaveComment, cantChange, commentFromQuestion } from './agnesExtras'
import {
  BRAIN_SUGGESTIONS_PANEL,
  BrainSuggestionsPanel,
  SUGGESTED_TEXT,
  suggestionsNotice,
  useBrainSuggestions,
} from './BrainSuggestionsPanel'
import {
  SOURCE_PANEL,
  ScrollFeed,
  SourceCardPanel,
  SourceNoteLayer,
  useBrainSentences,
  useSourceCard,
} from './SourceNotes'
import {
  AnswerEdits,
  changeWords,
  changesOf,
  refetchForTurn,
  headOf,
  readersSee,
  turnFates,
  useWorkingCopy,
  useWorkingCopyTools,
  type Publisher,
} from '../agnes-panel/workingCopy'
import { backTarget, stepBackOut, visitAt } from './backTarget'
import { brandNames } from '../../brand'

const EmbeddedEditor = lazy(() =>
  import('../artifact-editor/EmbeddedEditor').then((m) => ({ default: m.EmbeddedEditor })),
)

const RAIL_HOLD_QUERY = '(max-width: 1599px)'

function storage(): Storage | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

const RETURN_RE = /^\/artifacts(?:[?#]|$)/

function backHref(): string {
  const target = new URLSearchParams(window.location.search).get('return')
  return target && RETURN_RE.test(target) ? target : '/artifacts'
}

function standalone(): boolean {
  return document.documentElement.hasAttribute('data-standalone')
}

function editParam(): boolean {
  const value = new URLSearchParams(window.location.search).get('edit')
  return value === '1' || value === 'true'
}

const VIEW_TARGETS: Record<string, string> = {
  settings: 'pd-sheet',
  connections: 'pd-related',
}

function viewTarget(): string | null {
  return VIEW_TARGETS[new URLSearchParams(window.location.search).get('view') ?? ''] ?? null
}

function markParam(): boolean {
  return new URLSearchParams(window.location.search).get('mark') === 'final'
}

function withoutMark(): string {
  const params = new URLSearchParams(window.location.search)
  params.delete('mark')
  const query = params.toString()
  return `${window.location.pathname}${query ? `?${query}` : ''}${window.location.hash}`
}

function withoutEdit(): string {
  const params = new URLSearchParams(window.location.search)
  params.delete('edit')
  const rest = params.toString()
  return window.location.pathname + (rest ? `?${rest}` : '') + window.location.hash
}

function readingVersions(versions: VersionRow[]) {
  return versions.map((v) => ({
    number: v.number,
    note: v.note,
    summary: v.summary,
    author: v.author_name,
    author_user_id: v.author_user_id,
    at: (v.finalized_at ?? v.reserved_at ?? null) as string | null,
  }))
}

const PANEL_HASHES: Record<string, string> = {
  'pd-comments-section': 'comments',
  'pd-decisions': 'decisions',
}

function hashKey(hash: string): string {
  const raw = hash.replace(/^#/, '')
  try {
    return decodeURIComponent(raw)
  } catch {
    return raw
  }
}

function panelFor(hash: string): string | null {
  return PANEL_HASHES[hashKey(hash)] ?? null
}

function leftSection(oldUrl: string): boolean {
  const hash = URL.canParse(oldUrl) ? new URL(oldUrl).hash : ''
  return !!hash && !shellHash(hashKey(hash)) && !!sectionHash(hash)
}

function shellHash(key: string): boolean {
  return (
    key in PANEL_HASHES ||
    key === 'pd-watch' ||
    key.startsWith('rv-thread-') ||
    /^present(?:=|$)/.test(key) ||
    (SHEET_TARGETS as readonly string[]).includes(key)
  )
}

function sheetTarget(hash: string): string | null {
  const key = hashKey(hash)
  return (SHEET_TARGETS as readonly string[]).includes(key) ? key : null
}

function shareTarget(hash: string): boolean {
  const key = hashKey(hash)
  return key === 'access-requests' || key === 'pd-share'
}

function opensAtPlace(location: { search: string; hash: string }): boolean {
  const arrival = readArrival(location)
  if (arrival.thread !== null || arrival.present) return true
  return (
    !shellHash(hashKey(location.hash)) &&
    !shareTarget(location.hash) &&
    documentHash(location.hash) !== ''
  )
}

export interface ArtifactViewerState {
  page: Omit<ViewerPageProps<ArtifactView>, 'loading' | 'notFound' | 'failed'>
  overlays: ReactNode
}

export function useArtifactViewer(
  api: ApiClient,
  bootstrap: Bootstrap,
  id: string,
  enabled = true,
  search: SpaceSearch & { q?: string } = {},
): ArtifactViewerState {
  const client = useMemo(() => viewerApi(api, id), [api, id])
  const narrow = useNarrow('(max-width: 767px)')
  const queryClient = useQueryClient()
  const [early] = useState(() => (enabled ? matchEarlyFrame(id, window.location) : null))
  const scheme = useMotionEnv().dark ? 'dark' : 'light'
  const [adopted, setAdopted] = useState<HTMLIFrameElement | null>(null)
  const prepared = useMemo(
    () =>
      early && {
        adopt: (slot: HTMLElement) => {
          const node = adoptEarlyFrame(early, slot)
          if (node) setAdopted(node)
          return node
        },
        src: () => spareEarlySrc(early),
      },
    [early],
  )
  const afterFirst = useAfterFrame(1)
  const afterSecond = useAfterFrame(2)
  const artifact = useQuery({
    queryKey: VIEWER_KEYS.artifact(id),
    queryFn: () =>
      queryClient.getQueryData(VIEWER_KEYS.artifact(id)) === undefined
        ? client.firstArtifact()
        : client.artifact(),
    enabled,
    refetchInterval: (query) =>
      query.state.data !== undefined && unreachable(query.state.error) ? OUTAGE_POLL_MS : false,
  })
  const data = artifact.data
  const viewer = data?.viewer ?? null
  const trashed = data?.status === 'trashed'
  const brain = viewer?.is_brain === true && !trashed
  const brainRef = useRef(brain)
  brainRef.current = brain
  const manage = at(viewer?.level, 'manage')
  const [openedFullPage, setOpenedFullPage] = useState<boolean | null>(null)
  const fullPage = openedFullPage ?? (data ? data.open_as === 'full_page' : null)
  useEffect(() => {
    if (openedFullPage === null && data) setOpenedFullPage(data.open_as === 'full_page')
  }, [openedFullPage, data])
  const spaceContext = useQuery({
    queryKey: DETAIL_KEYS.context(id),
    queryFn: () => artifactDetailApi(api).context(id),
    enabled: enabled && !!artifact.data && artifact.data.status !== 'trashed',
    staleTime: 60_000,
  })
  const redesigned = spaceContext.data?.settings_redesign_enabled === true
  const viewerFlags = viewer && typeof viewer.has_pages === 'boolean' ? viewer : undefined
  const pageFlags = spaceContext.data ?? viewerFlags
  const flagsKnown = spaceContext.isSuccess || !!viewerFlags
  const flagsPending = spaceContext.isPending && !viewerFlags
  const spacesOn = !!pageFlags?.knowledge_spaces_enabled && !!pageFlags?.space_reader_enabled
  const trail = useSpaceTrail(api, id, data?.share_id, search, spacesOn)
  const spaceHome = useSpaceHome(api, id, spacesOn && !!pageFlags?.is_space)
  const navigationOff =
    !at(viewer?.level, 'manage') &&
    (trail.steps.length > 0
      ? trail.steps[0]!.navigation === false
      : !!pageFlags?.is_space && spaceHome.data?.navigation_enabled === false)
  const steps = navigationOff ? [] : trail.steps
  const appearsIn = useQuery({
    queryKey: ['artifact-detail', id, 'spaces'],
    queryFn: () => artifactDetailApi(api).spaces(id),
    enabled:
      afterSecond && spacesOn && !navigationOff && trail.steps.length === 0 && !pageFlags?.is_space,
    staleTime: 60_000,
  })
  const contentsKnown =
    !early ||
    (flagsKnown &&
      (!!pageFlags?.has_pages ||
        !spacesOn ||
        trail.steps.length > 0 ||
        (pageFlags?.is_space
          ? at(viewer?.level, 'manage') || spaceHome.isSuccess
          : appearsIn.isSuccess)))
  const readContents =
    !trail.pending &&
    (!!pageFlags?.has_pages ||
      (spacesOn &&
        !navigationOff &&
        (trail.steps.length > 0 ||
          !!pageFlags?.is_space ||
          (appearsIn.data?.data.length ?? 0) > 0)))
  const hasContents = contentsKnown ? readContents : early!.contents
  const [contentsChoice, setContentsChoice] = useState<boolean | null>(() => {
    try {
      const saved = window.sessionStorage.getItem('artifact-viewer:contents')
      return saved === null ? null : saved === '1'
    } catch {
      return null
    }
  })
  const [phoneContents, setPhoneContents] = useState(false)
  const [fullPageContents, setFullPageContents] = useState(false)
  const contentsOpen = narrow
    ? phoneContents
    : fullPage
      ? fullPageContents
      : (contentsChoice ?? hasContents)
  const setContentsOpen = (open: boolean) => {
    if (narrow) {
      setPhoneContents(open)
      if (open) setPanel(null)
      return
    }
    if (fullPage) {
      setFullPageContents(open)
      return
    }
    setContentsChoice(open)
    try {
      window.sessionStorage.setItem('artifact-viewer:contents', open ? '1' : '0')
    } catch {
      return
    }
  }
  const versions = useQuery({
    queryKey: VIEWER_KEYS.versions(id),
    queryFn: client.versions,
    enabled: data !== undefined && afterFirst,
  })
  const versionRows = versions.data?.rows
  const threads = useQuery({
    ...commentsQuery(api, id, false),
    select: (comments) => comments.data,
    enabled: data !== undefined && !trashed && afterFirst,
  })
  const owner = at(viewer?.level, 'owner')
  const requests = useQuery({
    queryKey: VIEWER_KEYS.requests(id),
    queryFn: client.requests,
    enabled: owner && !trashed && afterSecond,
  })

  const head = data?.head_version ?? null
  const arrival = useRef(readArrival(window.location))
  const [campaign] = useState(() => utmTags(window.location.search))
  const lang = useRouterState({ select: () => linkLanguage(window.location.search) })
  const [screen] = useState(
    () => new URLSearchParams(window.location.search).get('refresh') === 'auto',
  )
  const pendingPick = useRef<number | null>(null)
  const [arriving, setArriving] = useState(() => arrival.current.version !== null)
  const [picked, setPicked] = useState<number | null>(null)
  const [shownHead, setShownHead] = useState<number | null>(early?.version ?? null)
  useEffect(() => {
    if (head === null) return
    setShownHead((prev) => (prev === null || head < prev ? head : prev))
  }, [head])
  const current = shownHead ?? head
  const published =
    picked === null && head !== null && current !== null && head > current ? head : null
  useEffect(() => {
    if (screen && published !== null) setShownHead(published)
  }, [screen, published])
  const pick = (n: number | null) => {
    if (n === null || n === head) {
      setPicked(null)
      setShownHead(head)
    } else setPicked(n)
  }
  useEffect(() => {
    if (head === null || arrival.current.version === null) return
    if (!versionRows) {
      if (versions.isError) {
        arrival.current.version = null
        setArriving(false)
      }
      return
    }
    const asked = arrivalVersion(
      arrival.current.version,
      head,
      versionRows.map((v) => v.number),
    )
    arrival.current.version = null
    setArriving(false)
    if (asked === null) return
    pendingPick.current = asked
    setPicked(asked)
  }, [head, versionRows, versions.isError])
  const frameRef = useRef<HTMLIFrameElement | null>(null)
  const [embedsOn] = useState(() => artifactEmbedsOn())
  const player = useEmbedPlayer({ enabled: embedsOn, readerOrigin: readerOrigin(data?.url) })
  const { frameRef: playerFrame } = player
  const frameGen = useRef(0)
  const watched = useRef(new WeakSet<HTMLIFrameElement>())
  const onFrameLoad = useRef<(node: HTMLIFrameElement) => void>(() => undefined)
  const frameFor = useMemo(() => {
    const make = (key: string) => {
      const register = playerFrame(key)
      return (node: HTMLIFrameElement | null) => {
        frameRef.current = node
        register(node)
        if (node && !watched.current.has(node)) {
          watched.current.add(node)
          node.addEventListener('load', () => onFrameLoad.current(node))
        }
      }
    }
    return { reading: make('reading'), page: make('page') }
  }, [playerFrame])
  const [reloadTick, setReloadTick] = useState(0)
  const reloadFrame = () => setReloadTick((n) => n + 1)
  const [ticket, setTicket] = useState<{ key: string; value: string | null } | null>(
    early && { key: `${early.version}`, value: early.ticket },
  )
  const pendingReveal = useRef<string | null>(null)
  const revealOnAnchor = useRef<string | null>(null)
  const anchored = useRef<Set<string>>(new Set())
  const [translated, setTranslated] = useState<Readonly<Record<string, string>>>({})
  const mayComment = useRef<boolean | undefined>(undefined)
  const postToFrame = (message: Record<string, unknown>) => sendToFrame(frameRef.current, message)
  const showing = picked ?? current
  const versionBanner = useVersionBannerShut(id, showing)
  const [panel, setPanel] = useState<string | null>(
    () => panelFor(window.location.hash) ?? (arrival.current.comments ? 'comments' : null),
  )
  const [lastPanel, setLastPanel] = useState<string | null>(null)
  useEffect(() => {
    if (panel) setLastPanel(panel)
  }, [panel])
  const [presenting, setPresenting] = useState(false)
  const [presentMode, setPresentMode] = useState<'full' | 'window'>('window')
  const railTight = useNarrow(RAIL_HOLD_QUERY)
  const barTight = useNarrow('(max-width: 1440px)')
  useRailHold(railTight && panel !== null && !presenting)
  const playing = player.state !== null
  useEffect(() => {
    if (playing) setPresenting(false)
  }, [playing])
  const [highlight, setHighlight] = useState(false)
  const [changesShut, setChangesShut] = useState(false)
  const [dialog, setDialog] = useState<ViewerDialog>(null)
  const [sharing, setSharing] = useState(false)
  const [shareAsked, setShareAsked] = useState(() => shareTarget(window.location.hash))
  const [shareExtraDirty, setShareExtraDirty] = useState(false)
  const [shareGuestDraft, setShareGuestDraft] = useState(false)
  const [guestsOpen, setGuestsOpen] = useState(false)
  const detailClient = useMemo(() => artifactDetailApi(api), [api])
  const [watching, setWatching] = useState(() => hashKey(window.location.hash) === 'pd-watch')
  const [offering, setOffering] = useState(false)
  const [comparing, setComparing] = useState<{ from: number; to: number } | null>(null)
  const closeCompare = useCallback(() => setComparing(null), [])
  const closeSheet = () => {
    setSettings(null)
    if (sheetTarget(window.location.hash))
      window.history.replaceState(null, '', window.location.pathname + window.location.search)
  }
  const [settings, setSettings] = useState<string | null>(
    () => sheetTarget(window.location.hash) ?? viewTarget(),
  )
  const askedPage = search.page
  const onPage = !!askedPage && askedPage !== 'home'
  const scrollPlace: ScrollPlace = { artifactId: id, page: onPage ? askedPage : 'home' }
  const scrollPlaceRef = useRef(scrollPlace)
  scrollPlaceRef.current = scrollPlace
  const restoreFor = useRef<string | null>(null)
  const restoreTo = useRef<number | null>(null)
  const restoring = useRef<RestoreHold | null>(null)
  const restoreKey = `${scrollPlace.artifactId}:${scrollPlace.page}`
  if (restoreFor.current !== restoreKey) {
    restoreFor.current = restoreKey
    restoring.current = null
    restoreTo.current = opensAtPlace(window.location) ? null : readScroll(scrollPlace)
  }
  useEffect(() => {
    anchored.current = new Set()
    setTranslated({})
    if (!askedPage || askedPage === 'home') return
    pendingReveal.current = null
    setPicked(null)
    setComparing(null)
    setHighlight(false)
  }, [askedPage])
  useEffect(() => {
    const onHash = (event: HashChangeEvent) => {
      if (!window.location.hash && leftSection(event.oldURL)) {
        sendToFrame(frameRef.current, { type: 'pub-top' })
        return
      }
      const next = sheetTarget(window.location.hash)
      if (next) setSettings(next)
      const tab = panelFor(window.location.hash)
      if (tab) setPanel(tab)
      if (shareTarget(window.location.hash)) setShareAsked(true)
      const section =
        next || tab || shellHash(hashKey(window.location.hash))
          ? ''
          : sectionHash(window.location.hash)
      if (section) sendToFrame(frameRef.current, { type: 'pub-anchor', anchor: section.slice(1) })
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])
  const [seen, setSeen] = useState<Seen | null | undefined>(undefined)
  useEffect(() => {
    if (!viewer || settings !== 'pd-access') return
    if (at(viewer.level, 'owner')) {
      setSettings(null)
      if (!trashed) setSharing(true)
    }
  }, [viewer, settings, trashed])
  useEffect(() => {
    if (!viewer || !shareAsked) return
    setShareAsked(false)
    if (at(viewer.level, 'owner') && !trashed) setSharing(true)
  }, [viewer, shareAsked, trashed])
  const recentOn = bootstrap.switches?.artifact_recently_opened === true
  const statusOn = artifactStatusOn(bootstrap.artifacts)
  const recentlyOpenedOn = useCallback(() => recentOn, [recentOn])
  useRecordOpen(id, id, artifact.isSuccess && !trashed, detailClient.opened, recentlyOpenedOn)

  useEffect(() => {
    if (!data) return
    document.title = `${data.title || 'Untitled artifact'} — ${bootstrap.instance.name}`
  }, [data, bootstrap.instance.name])

  const earlierRead = useRef<{ value: Seen | null | undefined } | null>(null)
  useEffect(() => {
    if (!data || seen !== undefined) return
    earlierRead.current ??= { value: takeEarlierRead(id) }
    const earlier = earlierRead.current.value
    const boot = {
      id,
      title: '',
      versions: [],
      last_read: earlier === undefined ? (viewer?.last_read ?? null) : earlier,
    }
    setSeen(
      baseline(
        {
          ...boot,
          last_read: boot.last_read
            ? { version: boot.last_read.version, at: String(boot.last_read.at ?? '') }
            : null,
        },
        readSeen(id, storage()),
      ),
    )
  }, [data, id, seen, viewer])

  useEffect(() => {
    if (current === null || trashed || seen === undefined) return
    writeSeen(id, { version: current, at: new Date().toISOString() }, storage())
  }, [id, current, trashed, seen])

  const changes = useMemo(() => {
    if (!data || !versionRows || seen === undefined || seen === null) return null
    return whatChanged(
      {
        id,
        title: data.title ?? '',
        url: data.url,
        head,
        status: data.status,
        viewer: bootstrap.user.id,
        versions: readingVersions(versionRows),
      },
      threads.data ?? null,
      seen,
    )
  }, [data, versionRows, threads.data, seen, id, head, bootstrap.user.id])

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id] }),
      queryClient.invalidateQueries({ queryKey: DETAIL_KEYS.contentsPages(id) }),
    ])

  const brand = brandNames(bootstrap.instance).short
  const router = useRouter()
  const historyIndex = router.history.location.state.__TSR_index
  const [entry, setEntry] = useState({ id, index: historyIndex })
  if (entry.id !== id) setEntry({ id, index: historyIndex })
  useEffect(() => {
    if (hasArrival(arrival.current))
      void router.navigate({ href: withoutArrival(window.location), replace: true })
  }, [router])
  useEffect(() => {
    if (arrival.current.version !== null || head === null) return
    if (pendingPick.current !== null) {
      if (picked !== pendingPick.current) return
      pendingPick.current = null
    }
    const current = new URLSearchParams(window.location.search).get('version')
    if (current === (picked === null ? null : String(picked))) return
    void router.navigate({ href: withVersion(window.location, picked), replace: true })
  }, [picked, head, router])
  const editInPlace =
    bootstrap.switches?.artifact_agnes_panel === true &&
    manage &&
    !trashed &&
    !onPage &&
    viewer?.edit?.state === 'edit' &&
    viewer.edit.route === 'editor'
  const [embed, setEmbed] = useState<{ id: string; caret: EditorCaret | null } | null>(null)
  const goEditor = useCallback(
    (copyId: string, stay: boolean) =>
      void router.navigate({
        to: '/artifacts/edit/$working_copy_id',
        params: { working_copy_id: copyId },
        search: {
          ...(search.space ? { space: search.space, space_path: search.space_path } : {}),
          ...(stay ? { stay: 1 } : {}),
        },
        viewTransition: true,
      } as never),
    [router, search.space, search.space_path],
  )
  const openEditor = useMutation({
    mutationFn: (ask: { pageId?: string; inPlace?: boolean; caret?: EditorCaret | null }) =>
      client.openEditor(ask.pageId) as Promise<{ id: string } & EmbedCopy>,
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: (copy, ask) => {
      if (!ask.inPlace) return goEditor(copy.id, false)
      if (!embedsInViewer(copy, bootstrap.switches)) return goEditor(copy.id, true)
      setEmbed({ id: copy.id, caret: ask.caret ?? null })
    },
    onError: (err) => toast.error(humanError(err)),
  })
  const mutateEditor = openEditor.mutate
  const startEdit = () => {
    if (openEditor.isPending) return
    if (editInPlace) mutateEditor({ inPlace: true })
    else mutateEditor({ pageId: onPage ? askedPage : undefined })
  }
  const beginEditRef = useRef<(caret: EditorCaret) => void>(() => undefined)
  beginEditRef.current = (caret) => {
    if (!openEditor.isPending) mutateEditor({ inPlace: true, caret })
  }
  const reopenToEdit = () => setSettings('lifecycle')
  const saveStatus = useArtifactSave(api, id, 'Status saved.')
  const markFinal = useMarkFinal(api)
  const markFinalOpen = markFinal.open
  const removeFromBrain = useRemoveFromBrain(api, id, data?.can_add_to_brain === true)
  const [markAsked] = useState(markParam)
  const markHandled = useRef(false)
  useEffect(() => {
    if (!markAsked || markHandled.current || !data) return
    markHandled.current = true
    router.history.replace(withoutMark())
    if (data.status !== 'draft' || !at(data.viewer?.level, 'manage')) return
    markFinalOpen([detailTarget(id, data)])
  }, [markAsked, data, id, router, markFinalOpen])
  const [editAsked] = useState(editParam)
  const editHandled = useRef(false)
  useEffect(() => {
    if (!editAsked || editHandled.current || !data) return
    editHandled.current = true
    router.history.replace(withoutEdit())
    const entry = data.viewer?.edit
    const href = entry ? editHref(entry, id) : null
    if (href) window.location.assign(href)
    else if (entry?.state === 'edit')
      mutateEditor(editInPlace ? { inPlace: true } : { pageId: onPage ? askedPage : undefined })
    else if (entry?.state === 'final') {
      setSettings('lifecycle')
      toast.info('This page is Final. Reopen it as a draft to edit.')
    } else
      toast.error(
        'This page can’t be edited from here right now. It may be final, or editing may not be available to you.',
      )
  }, [editAsked, data, id, mutateEditor, router, editInPlace, onPage, askedPage])

  const act = useMutation({
    mutationFn: async (run: { kind: string; call: () => Promise<unknown>; done: string }) => {
      await run.call()
      return run
    },
    meta: { errorShownInline: true },
    onSuccess: async (run) => {
      setDialog(null)
      if (run.kind === 'trash') setComparing(null)
      if (run.kind === 'purge') {
        toast.success(run.done)
        window.location.assign('/artifacts')
        return
      }
      toast.success(run.done)
      await refresh()
    },
  })
  const busy = act.isPending
  const error = act.error ? humanError(act.error) : undefined

  const confirmCalls: Record<ConfirmKind, { call: () => Promise<unknown>; done: string }> = {
    trash: { call: client.trash, done: 'Moved to trash' },
    restore: { call: client.restore, done: 'Restored' },
    purge: { call: client.purge, done: 'Purged' },
    rotate: { call: client.rotateLink, done: 'Link rotated' },
    'clear-password': { call: client.clearPassword, done: 'Password cleared' },
    discard: {
      call: async () => {
        const editor = editorApi(api)
        let cursor: string | undefined
        let found = false
        for (let page = 0; page < 20 && !found; page++) {
          const mine = await editor.mine(cursor)
          const copy = mine.data.find((c) => c.artifact_id === id && c.kind !== 'html')
          if (copy) {
            await editor.remove(copy.id, copy.revision)
            if (bootstrap.user.id)
              await clearLocal(recordKey(String(bootstrap.user.id), copy.id)).catch(() => undefined)
            found = true
          } else if (!mine.has_more || !mine.next_cursor) break
          else cursor = mine.next_cursor
        }
        if (!found) throw new Error('There were no unpublished changes left to discard.')
        await queryClient.invalidateQueries({ queryKey: EDITOR_KEYS.mine })
      },
      done: 'Unpublished changes discarded',
    },
  }

  const decide = useMutation({
    mutationFn: (v: { id: string; decision: 'approve' | 'decline' }) =>
      client.decide(v.id, v.decision),
    onSuccess: (result, v) => {
      if (result === null) toast.info(ACCESS_REQUEST_CLOSED)
      else
        toast.success(
          v.decision === 'approve' ? 'Approved. They can open it as Reader' : 'Request declined',
        )
      queryClient.setQueryData<typeof requests.data>(VIEWER_KEYS.requests(id), (rows) =>
        rows?.filter((row) => row.id !== v.id),
      )
      void queryClient.invalidateQueries({ queryKey: VIEWER_KEYS.requests(id) })
    },
  })

  const copy = (text: string, what: string, title?: string | null) => {
    if (title === undefined) void copyText(text, { copied: `${what} copied` })
    else void copyTitledLink(text, title, { copied: `${what} copied` })
  }

  const [agnesPassage, setAgnesPassage] = useState<AgnesPassage | null>(null)
  const clearAgnesPassage = useCallback(() => setAgnesPassage(null), [])
  const agnesOn =
    bootstrap.switches?.artifact_agnes_panel === true &&
    (viewer?.agnes_panel ?? !!viewer?.ask_url) &&
    !trashed
  const agnesEdits =
    agnesOn &&
    manage &&
    viewer?.edit?.state === 'edit' &&
    (viewer.edit.route === 'agnes' || viewer.edit.route === 'editor')
  const wc = useWorkingCopy(api, id, (agnesOn || editInPlace) && manage)
  const embedTarget = editInPlace ? embed : null
  const embedVisible = embedTarget !== null && picked === null && !comparing
  const [handle, setHandle] = useState<EditorHandle | null>(null)
  const handleRef = useRef<EditorHandle | null>(null)
  handleRef.current = embedTarget ? handle : null
  const holdLink = useRef<AgnesHoldLink>({
    flush: async () => (await handleRef.current?.flush()) ?? true,
    reload: async (marks) => {
      await handleRef.current?.reload(marks)
    },
    revision: () => handleRef.current?.revision() ?? 0,
  })
  const hold = useAgnesHold(holdLink, brand)
  const editorHeld = embedTarget !== null && hold.held
  const [queuedAsk, setQueuedAsk] = useState<{
    prompt: string
    passage: AgnesPassage | null
  } | null>(null)
  const [classicOpen, setClassicOpen] = useState(false)
  const [frameHeld, setFrameHeld] = useState(false)
  const [typedBusy, setTypedBusy] = useState(false)
  const [tipShown, setTipShown] = useState(false)
  const [hintSeen, setHintSeen] = useState(() => ({
    html: editHintSeen('html'),
    markdown: editHintSeen('markdown'),
  }))
  const hintKind = useRef<EditHintKind>('html')
  const markHintSeen = () => {
    const kind = hintKind.current
    setHintSeen((seen) => ({ ...seen, [kind]: true }))
    try {
      window.localStorage.setItem(`${EDIT_HINT_KEY}:${kind}`, '1')
    } catch {
      return
    }
  }
  const savedState = handle?.status.state
  const savedRevision = handle?.status.currentRevision
  const refetchCopy = wc.query.refetch
  const embedding = embedTarget !== null
  useEffect(() => {
    if (embedding && savedState === 'saved') void refetchCopy()
  }, [embedding, savedState, savedRevision, refetchCopy])
  const [typedHere, setTypedHere] = useState(false)
  const copyKey = wc.copy?.id ?? null
  useEffect(() => {
    if (!handle) setTypedHere(false)
    else if (savedState === 'saving' && !editorHeld) setTypedHere(true)
  }, [handle, savedState, editorHeld])
  useEffect(() => setTypedHere(false), [copyKey])
  const agnesOutcomes = useAgnesOutcomes(id)
  const agnesThread = useRef<Parameters<typeof lastTurnId>[0] | null>(null)
  const noteOutcome = (text: string) => {
    if (agnesThread.current) agnesOutcomes.record(lastTurnId(agnesThread.current), text)
  }
  const publisher = (version: number): Publisher | null => {
    const row = versionRows?.find((v) => v.number === version)
    if (!row) return null
    const me = bootstrap.user.id != null && String(row.author_user_id) === String(bootstrap.user.id)
    const ago = versionWhen(row)
    const when = !ago || /ago|now|yesterday/.test(ago) ? ago : `on ${ago}`
    return { who: me ? 'You' : row.author_name || 'Someone', when }
  }
  const [changeCount, setChangeCount] = useState<number | null>(null)
  const copyRevision = wc.copy ? `${wc.copy.id}:${wc.copy.revision}` : null
  useEffect(() => setChangeCount(null), [copyRevision])
  const [justTyped, setJustTyped] = useState(false)
  useEffect(() => setJustTyped(false), [copyRevision])
  const barSpace = narrow && !trashed && panel === null && (!!wc.copy || typedBusy || justTyped)
  useEffect(() => {
    if (!barSpace) return
    const html = document.documentElement
    html.setAttribute('data-copy-bar', '')
    return () => html.removeAttribute('data-copy-bar')
  }, [barSpace])
  const leaveCommentRef = useRef<(answer: AskAnswer) => void>(() => undefined)
  const wcTools = useWorkingCopyTools({
    copy: trashed ? null : wc.copy,
    changeCount,
    client: wc.client,
    brand,
    publisher,
    onlyYou: !!data && onlyOwnerCanOpen(data, bootstrap.artifacts?.public_links !== false),
    onPublished: (version) => {
      agnesOutcomes.recordFates(turnFates(wc.kept, { published: version }))
      noteOutcome(`Published as v${version}`)
      setPicked(null)
      setShownHead(version)
      void refresh()
    },
    onDiscarded: () => {
      agnesOutcomes.recordFates(turnFates(wc.kept, 'discarded'))
      noteOutcome('Changes discarded')
      setPicked(null)
      setComparing(null)
      void refresh().then(() => setShownHead(null))
    },
    onStale: () => void wc.query.refetch(),
    onSeeChanges: (from, to) => setComparing({ from, to }),
    onRebase: () => mutateEditor({ inPlace: editInPlace }),
    editor:
      embedTarget && handle
        ? {
            status:
              handle.status.state === 'saved' && (!wc.copy || !typedHere)
                ? null
                : savedWord(handle.status),
            publish: handle.publish,
            discard: handle.discard,
            rebase: handle.rebase,
          }
        : null,
    pending: typedBusy ? 'Saving your edit…' : null,
  })
  const copyHead = wc.copy ? headOf(wc.copy) : null
  useEffect(() => {
    if (copyHead !== null && head !== null && copyHead > head) {
      void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id] })
      void queryClient.invalidateQueries({ queryKey: DETAIL_KEYS.contentsPages(id) })
    }
  }, [copyHead, head, id, queryClient])
  const copyOnScreen =
    !!wc.copy && !trashed && picked === null && !comparing && !(askedPage && askedPage !== 'home')
  const [diffShown, setDiffShown] = useState(true)
  const agnes = useAgnesPanel(api, {
    id,
    on: agnesOn,
    active: panel === AGNES_PANEL,
    brand,
    ideas: data?.chat_suggested_questions ?? [],
    version: showing,
    editing: agnesEdits,
    copyBase: copyOnScreen && wc.copy ? wc.copy.base_version : null,
    copyRow:
      embedTarget && hold.note ? (
        <Note tone="warn">{hold.note}</Note>
      ) : narrow && wc.copy && !trashed ? (
        wcTools.compact(
          <Button type="button" variant="invisible" size="small" onClick={() => setPanel(null)}>
            See page
          </Button>,
        )
      ) : undefined,
    outcomes: agnesOutcomes.outcomes,
    passage: agnesPassage,
    onClearPassage: clearAgnesPassage,
    answerExtra: (answer, thread) =>
      manage ? (
        <AnswerEdits
          answer={answer}
          copy={wc.kept}
          client={wc.client}
          brand={brand}
          onRestored={() => void wc.query.refetch()}
          hold={embedTarget ? hold.around : undefined}
          fate={answer.turnId ? agnesOutcomes.fates[answer.turnId] : undefined}
          past={
            answer !== thread.answer &&
            wc.query.isFetched &&
            !(answer.turnId && agnesOutcomes.outcomes[answer.turnId])
          }
        />
      ) : mayComment.current === true && cantChange(answer) ? (
        <LeaveComment onClick={() => leaveCommentRef.current(answer)} />
      ) : null,
    onTurnDone: ({ turnId }) => {
      if (!manage) return
      void refetchForTurn(wc.query.refetch, turnId).then((turn) => {
        if (!turn) return
        setDiffShown(true)
        setPicked(null)
      })
    },
    onTool: embedTarget
      ? hold.onTool
      : (tool) => {
          if (changesPage(tool)) setFrameHeld(true)
        },
    beforeAsk: embedTarget ? hold.beforeAsk : undefined,
    held: editorHeld,
  })
  agnesThread.current = agnes.thread
  const { observe } = hold
  const agnesAnswer = agnes.thread.answer
  useEffect(() => observe(agnesAnswer), [observe, agnesAnswer])
  const sendAgnes = agnes.send
  const agnesBusy = agnes.busy
  useEffect(() => {
    if (!agnesBusy) setFrameHeld(false)
  }, [agnesBusy])
  useEffect(() => {
    if (!queuedAsk) return
    if (!agnes.on || panel !== AGNES_PANEL) {
      setQueuedAsk(null)
      return
    }
    if (agnesBusy) return
    setQueuedAsk(null)
    void sendAgnes(queuedAsk.prompt, queuedAsk.passage)
  }, [queuedAsk, agnes.on, panel, agnesBusy, sendAgnes])
  useFocusBackToAgnes(panel === AGNES_PANEL, panel === null)
  const restoredAgnes = useRef(false)
  useEffect(() => {
    if (!agnes.on) return
    if (!restoredAgnes.current) {
      restoredAgnes.current = true
      if (panel === null && agnesWasOpen(id)) {
        setPanel(AGNES_PANEL)
        return
      }
    }
    rememberAgnesOpen(id, panel === AGNES_PANEL)
  }, [agnes.on, panel, id])
  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const data = event.data as { type?: string; count?: number } | null
      if (data?.type !== 'agnes-embed-diff-count') return
      if (!copyShownRef.current || event.source !== frameRef.current?.contentWindow) return
      setChangeCount(Number(data.count) || 0)
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [])
  const agnesOnRef = useRef(agnes.on)
  const copyShownRef = useRef(false)
  const diffShownRef = useRef(true)
  agnesOnRef.current = agnes.on
  const openAgnes = () => {
    if (narrow) setPhoneContents(false)
    setPanel(AGNES_PANEL)
    agnes.focus()
  }
  const openAgnesRef = useRef(openAgnes)
  openAgnesRef.current = openAgnes
  const askAgnes = (prompt: string | null, passage: AgnesPassage | null) => {
    if (narrow) setPhoneContents(false)
    setClassicOpen(false)
    setPanel(AGNES_PANEL)
    if (prompt) setQueuedAsk({ prompt, passage })
    else {
      setAgnesPassage(passage)
      agnes.focus()
    }
  }
  const askAgnesRef = useRef(askAgnes)
  askAgnesRef.current = askAgnes
  const headRow = versionRows?.find((v) => v.number === head)
  const headKind = wc.kept?.kind ?? (headRow?.source_type === 'html' ? 'html' : null)
  const htmlKind = headKind === 'html' || headKind === 'composed'
  hintKind.current = htmlKind ? 'html' : 'markdown'
  const quickOn = agnes.on && agnesEdits && htmlKind && !onPage
  const quickOnRef = useRef(quickOn)
  quickOnRef.current = quickOn
  const beginOn =
    editInPlace &&
    !embedTarget &&
    wc.query.isSuccess &&
    picked === null &&
    !comparing &&
    (wc.copy ? wc.copy.kind === 'markdown' : showing === head && wc.kept?.kind !== 'html')
  const undoOn =
    agnesEdits &&
    !!wc.copy &&
    diffShown &&
    !onPage &&
    picked === null &&
    !comparing &&
    !trashed &&
    !embedTarget
  const frameExtra = {
    beginEdit: beginOn,
    undo: undoOn,
    readonly: bootstrap.switches?.artifact_agnes_panel === true && !manage && !trashed,
    held: frameHeld && htmlKind && !embedTarget,
    tipShown,
    editHint:
      !hintSeen[htmlKind ? 'html' : 'markdown'] && (beginOn || (agnesEdits && htmlKind && !onPage)),
    edit:
      agnesEdits &&
      htmlKind &&
      !onPage &&
      !comparing &&
      picked === null &&
      (!!wc.copy || showing === head),
    quick: quickOn ? Object.keys(QUICK_PROMPTS) : [],
    suggest: brain,
  }
  const typed = useTypedEdits({
    api,
    artifactId: id,
    enabled: frameExtra.edit,
    beginEnabled: beginOn,
    undoEnabled: undoOn,
    kind: headKind,
    copy: () => wc.kept,
    head: () => head,
    frame: () => frameRef.current,
    post: postToFrame,
    onBegin: (quote) =>
      beginEditRef.current({
        exact: quote.exact,
        prefix: quote.prefix,
        suffix: quote.suffix,
        edge: quote.edge,
        key: quote.key,
        format: quote.format,
        scrollTop: scrolled.current,
      }),
    onStale: () => {
      void wc.query.refetch()
      void refresh()
    },
    onOutdated: () => {
      void wc.query.refetch()
      reloadFrame()
    },
    onChanged: () => {
      setJustTyped(true)
      scrollTo.current = scrolled.current
      void wc.query.refetch()
    },
    onUndone: () => {
      scrollTo.current = scrolled.current
      void wc.query.refetch().then(reloadFrame)
    },
  })
  const scrolled = useRef(0)
  const scrollTo = useRef<number | null>(null)
  const typedRef = useRef(typed)
  typedRef.current = typed
  useBlocker({
    shouldBlockFn: async () => {
      if (handleRef.current) {
        await handleRef.current.flush().catch(() => false)
        return false
      }
      if (!typedRef.current.editing && !typedRef.current.busy) return false
      postToFrame({ type: 'pub-edit-flush' })
      for (let waited = 0; waited < 5000; waited += 100) {
        await new Promise((done) => window.setTimeout(done, 100))
        if (!typedRef.current.editing && !typedRef.current.busy) break
      }
      return false
    },
    enableBeforeUnload: () =>
      typedRef.current.editing ||
      typedRef.current.busy ||
      (handleRef.current !== null && handleRef.current.status.state !== 'saved'),
  })
  useEffect(() => setTypedBusy(typed.busy), [typed.busy])
  useEffect(() => {
    const peek = (on: boolean) => sendToFrame(frameRef.current, { type: 'pub-peek', on })
    const down = (event: KeyboardEvent) => {
      if (event.key === 'Alt' && !event.ctrlKey && !event.metaKey) peek(true)
    }
    const up = (event: KeyboardEvent) => {
      if (event.key === 'Alt') peek(false)
    }
    const blur = () => peek(false)
    window.addEventListener('keydown', down)
    window.addEventListener('keyup', up)
    window.addEventListener('blur', blur)
    return () => {
      window.removeEventListener('keydown', down)
      window.removeEventListener('keyup', up)
      window.removeEventListener('blur', blur)
    }
  }, [])
  const frameExtraRef = useRef(frameExtra)
  frameExtraRef.current = frameExtra
  const frameExtraKey = JSON.stringify(frameExtra)
  const askLabel = agnes.on ? `Ask ${brand}` : ''
  const askLabelRef = useRef(askLabel)
  askLabelRef.current = askLabel
  const hides = readerHides(data, viewer?.level)
  const presentable = head !== null && data?.presentation !== 'off' && !hides.has('present')
  const autoPresent = useRef<{ slide: number | null } | null>(null)
  const autoDecided = useRef(false)
  useEffect(() => {
    if (!data || autoDecided.current) return
    autoDecided.current = true
    const asked = arrival.current
    if (asked.present) {
      asked.present = false
      if (presentable) autoPresent.current = { slide: asked.slide }
      return
    }
    if (
      data.presentation === 'start' &&
      asked.version === null &&
      !asked.comments &&
      !asked.thread &&
      (!askedPage || askedPage === 'home') &&
      presentable
    )
      autoPresent.current = { slide: null }
  }, [data, presentable, askedPage])
  const pagesWanted = !!pageFlags?.has_pages || !!askedPage
  const pageList = useQuery({
    ...pagesQuery(api, id),
    enabled: enabled && pagesWanted,
  })
  const changedList = useQuery({
    queryKey: EDITOR_KEYS.changed(id),
    queryFn: () => changedPages(editorApi(api), id),
    enabled: enabled && afterSecond && !!viewer?.edit && !trashed && hasContents,
    refetchOnMount: 'always',
  })
  const isChanged = (page: string | null) => changedList.data?.has(draftKey(page)) === true
  const viewedPage = askedPage
    ? ((pageList.data ?? []).find((p) => p.id === askedPage && p.id !== 'home' && !p.trashed_at) ??
      null)
    : null
  const shownPage = onPage && viewedPage ? viewedPage.id : null
  const brainArtifact = brain && !onPage ? id : null
  const suggestions = useBrainSuggestions(api, brainArtifact)
  const suggestionCount =
    brainArtifact && !suggestions.isError ? (suggestions.data?.length ?? 0) : 0
  const suggestionsGone = suggestions.isError || (suggestions.isSuccess && suggestionCount === 0)
  useEffect(() => {
    if (panel === BRAIN_SUGGESTIONS_PANEL && (brainArtifact === null || suggestionsGone))
      setPanel(null)
  }, [panel, brainArtifact, suggestionsGone])
  const [sourceSid, setSourceSid] = useState<string | null>(null)
  const [bpMarks, setBpMarks] = useState<{ marks: BpMark[]; edge: number | null } | null>(null)
  const scrollFeed = useMemo(() => new ScrollFeed(), [])
  const pageScroll = usePageScroll({
    eligible:
      !presenting && !comparing && (narrow || (panel === null && !(contentsOpen && hasContents))),
    holding: presenting,
    onOffset: (y) => {
      scrolled.current = y
      scrollFeed.set(0)
      if (keepsRestore(restoring.current, y, Date.now())) return
      restoring.current = null
      writeScroll(scrollPlaceRef.current, y)
    },
  })
  const pageScrollOn = useRef(pageScroll.active)
  pageScrollOn.current = pageScroll.active
  const sourceCard = useSourceCard(api, id, brainArtifact ? sourceSid : null, showing, head)
  const brainSentences = useBrainSentences(api, brainArtifact, showing, head)
  const bpSentencesRef = useRef<BpSentence[] | null>(null)
  bpSentencesRef.current = brainSentences.data ?? null
  useEffect(() => {
    if (panel === null) setSourceSid(null)
    else if (panel === SOURCE_PANEL && (brainArtifact === null || sourceSid === null))
      setPanel(null)
  }, [panel, brainArtifact, sourceSid])
  const openSource = (sid: string) => {
    if (panel === SOURCE_PANEL && sourceSid === sid) {
      setPanel(null)
      return
    }
    setSourceSid(sid)
    setPanel(SOURCE_PANEL)
  }
  const pageMissing = onPage && pageList.isSuccess && !viewedPage
  const pageVersion =
    viewedPage && search.page_version && search.page_version <= (viewedPage.latest_version ?? 0)
      ? search.page_version
      : (viewedPage?.head_version ?? null)
  const homeHref = () => {
    const params = new URLSearchParams(window.location.search)
    params.delete('page')
    params.delete('page_version')
    const rest = params.toString()
    return `/artifacts/${encodeURIComponent(id)}${rest ? `?${rest}` : ''}`
  }
  const goHome = () => void router.navigate({ href: homeHref() })
  const pageTitles = useMemo(
    () =>
      Object.fromEntries(
        (pageList.data ?? [])
          .filter((p) => p.id !== 'home')
          .map((p) => [p.id, p.title || 'Untitled page']),
      ),
    [pageList.data],
  )
  const commentsCtx = {
    translatedFrom: (t: { id: string }) => translated[t.id] ?? null,
    api,
    id: enabled && afterFirst ? id : '',
    imagesEnabled: !!pageFlags?.knowledge_spaces_enabled,
    trashed,
    pages: pageTitles,
    allPages: flagsPending
      ? undefined
      : pageList.isSuccess
        ? Object.keys(pageTitles).length > 0
        : !!pageFlags?.has_pages,
    pagesPending:
      (!askedPage && !trashed && !artifact.isError && flagsPending) ||
      (pagesWanted && pageList.isPending),
    onOpenPage: data?.url
      ? (pageId: string) =>
          void router.navigate({
            to: '.',
            search: (prev: Record<string, unknown>) => ({
              ...prev,
              page: pageId,
              page_version: undefined,
            }),
          } as never)
      : undefined,
    manage,
    versions: (versionRows ?? []).map((v) => v.number).sort((a, b) => b - a),
    head,
    reviewUrl: data?.review_url ?? null,
    foldUrl:
      manage &&
      data?.share_id &&
      viewer?.may_start_chat &&
      data.status !== 'final' &&
      data.status !== 'trashed'
        ? `/chat?artifact=${encodeURIComponent(data.share_id)}`
        : null,
    onShowVersion: (n: number) => {
      pick(n)
      if (onPage) goHome()
    },
    onShowPassage: (thread: { id: string; version_number?: number | null }) => {
      if (onPage) {
        pendingReveal.current = thread.id
        pick(thread.version_number || null)
        goHome()
        return
      }
      if (anchored.current.has(thread.id)) {
        postToFrame({ type: 'pub-reveal', tid: thread.id })
        return
      }
      if (thread.version_number && thread.version_number !== showing) {
        pendingReveal.current = thread.id
        pick(thread.version_number)
        return
      }
      postToFrame({ type: 'pub-reveal', tid: thread.id })
    },
  }
  const comments = useComments(commentsCtx)
  const anchors = useMemo(
    () =>
      comments.visible
        .filter(
          (th) =>
            th.kind !== 'document' &&
            th.selector &&
            (shownPage
              ? th.page_id === shownPage || th.page_canonical_id === shownPage
              : !th.page_id || th.page_id === 'home'),
        )
        .map((th) => {
          const s = th.selector as { exact?: string; prefix?: string; suffix?: string }
          return {
            tid: th.id,
            exact: s.exact ?? '',
            prefix: s.prefix ?? '',
            suffix: s.suffix ?? '',
          }
        })
        .filter((x) => x.exact),
    [comments.visible, shownPage],
  )
  mayComment.current = comments.query.data?.may_comment
  leaveCommentRef.current = (answer) => {
    comments.setPassage(
      answer.quote && !copyShownRef.current
        ? { exact: answer.quote, prefix: '', suffix: '' }
        : null,
    )
    comments.setDraft(commentFromQuestion(answer.question))
    setPanel('comments')
  }
  const canComment = comments.query.data?.may_comment === true && !trashed
  const passageTarget =
    !trashed &&
    !presenting &&
    !comparing &&
    !hides.has('copy_link') &&
    !!data?.url &&
    (!onPage || !!shownPage)
      ? { url: data?.url ?? null, version: onPage ? pageVersion : showing, page: shownPage }
      : null
  const passageRef = useRef(passageTarget)
  passageRef.current = passageTarget
  const canLink = passageTarget !== null
  useEffect(() => {
    postToFrame({
      type: 'pub-config',
      comment: canComment,
      link: canLink,
      ask: askLabel,
      ...frameExtraRef.current,
    })
  }, [canComment, canLink, askLabel, frameExtraKey])
  const anchorsRef = useRef(anchors)
  anchorsRef.current = anchors
  useEffect(() => {
    postToFrame({ type: 'pub-anchors', anchors })
  }, [anchors])
  const commentsCtxRef = useRef(commentsCtx)
  commentsCtxRef.current = commentsCtx
  const { setPassage, setOffer, setDraft, focus, showAll, setPlaces } = comments
  useEffect(() => setPlaces(null), [askedPage, setPlaces])
  const selectPassage = useRef(comments.select)
  selectPassage.current = comments.select
  const panelNow = useRef(panel)
  panelNow.current = panel
  const threadList = comments.query.data?.data
  useEffect(() => {
    const tid = arrival.current.thread
    if (!tid || !threadList || head === null) return
    arrival.current.thread = null
    const thread = threadList.find((th) => th.id === tid)
    if (!thread) return
    if (thread.status && thread.status !== 'open') showAll()
    focus(thread.id)
    if (thread.kind === 'document' || !thread.selector) return
    const elsewhere = !!thread.version_number && thread.version_number !== showing
    if (elsewhere || anchored.current.has(thread.id)) commentsCtxRef.current.onShowPassage(thread)
    else revealOnAnchor.current = thread.id
  }, [threadList, focus, showAll, head, showing])
  useEffect(() => {
    setPassage(null)
    setOffer(null)
  }, [askedPage, setPassage, setOffer])
  useEffect(() => {
    postToFrame({ type: 'pub-active', tid: panel === 'comments' ? (comments.active ?? '') : '' })
  }, [comments.active, panel])
  useEffect(() => {
    setPassage(null)
    setOffer(null)
    setAgnesPassage(null)
  }, [showing, setPassage, setOffer])
  const onFrameReady = useRef(() => {})
  onFrameReady.current = () => {
    setFrameSelecting(false)
    setBpMarks(null)
    scrollFeed.set(0)
    if (brainRef.current) postToFrame(bpReport(bpSentencesRef.current))
    postToFrame({ type: 'pub-anchors', anchors: anchorsRef.current })
    postToFrame({
      type: 'pub-config',
      comment: mayComment.current === true && (!copyShownRef.current || diffShownRef.current),
      commentChanged: !copyShownRef.current,
      link: passageRef.current !== null && !copyShownRef.current,
      ask: askLabelRef.current,
      ...frameExtraRef.current,
    })
    const restore = restoreTo.current
    restoreTo.current = null
    if (scrollTo.current !== null) {
      pageScroll.restore(scrollTo.current, frameRef.current)
      scrollTo.current = null
    } else if (restore !== null && !pendingReveal.current) {
      restoring.current = holdRestore(restore, Date.now())
      pageScroll.restore(restore, frameRef.current, true)
    }
    if (pendingReveal.current) {
      const tid = pendingReveal.current
      pendingReveal.current = null
      window.setTimeout(() => postToFrame({ type: 'pub-reveal', tid }), 200)
    }
  }
  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (typedRef.current.handle(event)) return
      const msg = frameMessage(event, frameRef.current)
      if (!msg) return
      if (bridgeRef.current(msg)) return
      if (
        (msg.type === 'pub-comment' ||
          msg.type === 'pub-ask' ||
          msg.type === 'pub-select' ||
          msg.type === 'pub-passage-link') &&
        (msg.page ?? null) !== shownPageRef.current
      )
        return
      if (msg.type === 'pub-ready') onFrameReady.current()
      else if (msg.type === 'pub-comment') {
        const quote = framePassage(msg)
        if (!quote || mayComment.current !== true || msg.changed === true) return
        setPassage(quote)
        if (msg.suggest === true && brainRef.current)
          setDraft((now) => (now.trim() ? now : SUGGESTED_TEXT))
        setPanel('comments')
      } else if (msg.type === 'pub-ask') {
        const asked = framePassage(msg)
        if (!asked || !agnesOnRef.current || msg.page != null) return
        if (msg.quick !== undefined) {
          if (isQuickPrompt(msg.quick) && quickOnRef.current && typedRef.current.allowAction())
            askAgnesRef.current(QUICK_PROMPTS[msg.quick], asked)
          return
        }
        setAgnesPassage(asked)
        openAgnesRef.current()
      } else if (msg.type === 'pub-select-clear') {
        setFrameSelecting(false)
      } else if (msg.type === 'pub-select') {
        if (msg.pending === true) return
        setFrameSelecting(true)
        const selected = framePassage(msg)
        if (!selected) return
        if (panelNow.current === AGNES_PANEL) {
          if (agnesOnRef.current && msg.page == null) setAgnesPassage(selected)
          return
        }
        if (panelNow.current !== 'comments' || mayComment.current !== true || msg.changed === true)
          return
        selectPassage.current(selected)
      } else if (msg.type === 'pub-passage-link') {
        const target = passageRef.current
        const url = target && passageLink(target.url, target.version, target.page, msg.fragment)
        if (!url) return
        void copyText(url, { copied: 'Link copied', failed: null }).then((ok) => {
          if (!ok) setDialog({ kind: 'passage-link', url })
        })
      } else if (msg.type === 'pub-anchored' && Array.isArray(msg.tids)) {
        const tids = msg.tids.filter((x): x is string => typeof x === 'string')
        anchored.current = new Set(tids)
        setTranslated(translatedOf(msg.translated, anchored.current))
        setPlaces((now) =>
          now && now.length === tids.length && now.every((id, i) => id === tids[i]) ? now : tids,
        )
        const waiting = revealOnAnchor.current
        if (waiting && anchored.current.has(waiting)) {
          revealOnAnchor.current = null
          postToFrame({ type: 'pub-reveal', tid: waiting })
        }
      } else if (msg.type === 'pub-edit-hint-shown') {
        markHintSeen()
      } else if (msg.type === 'pub-edit-tip-shown') {
        setTipShown(true)
      } else if (msg.type === 'pub-scroll') {
        if (pageScrollOn.current) return
        const y = Number(msg.y)
        scrolled.current = Number.isFinite(y) && y > 0 ? y : 0
        scrollFeed.set(scrolled.current)
        reportContentScroll(scrolled.current)
        const reported = typeof msg.page === 'string' ? msg.page : 'home'
        if (reported !== scrollPlaceRef.current.page) return
        if (msg.settled !== true && keepsRestore(restoring.current, scrolled.current, Date.now()))
          return
        restoring.current = null
        writeScroll(scrollPlaceRef.current, scrolled.current)
      } else if (msg.type === 'pub-bp-marks') {
        if (msg.page != null) return
        const marks = parseBpMarks(msg)
        if (marks) setBpMarks({ marks, edge: parseBpEdge(msg) })
      } else if (msg.type === 'pub-open' && typeof msg.tid === 'string') {
        focus(msg.tid)
        setPanel('comments')
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [setPassage, setDraft, focus, setPlaces, scrollFeed])
  const shownPageRef = useRef<string | null>(null)
  shownPageRef.current = shownPage
  const securityContext = `${bootstrap.user.id ?? ''}`
  const liveOn =
    enabled &&
    !!data &&
    (data.data_mode ?? 'none') !== 'none' &&
    !trashed &&
    !onPage &&
    !comparing &&
    showing !== null &&
    !!data.url &&
    !locked(data)
  const ticketValue = ticket && ticket.key === `${showing}` ? ticket.value : null
  const liveContext = liveOn ? `${securityContext}|${id}|${showing}|${ticketValue ?? ''}` : null
  const live = useLiveData(liveContext, {
    readStatus: async (signal) => {
      const { data: body, response } = await api.GET('/api/artifacts/{artifact_id}/data-status', {
        params: {
          path: { artifact_id: id },
          query: { version: showing!, ...(ticketValue ? { frame: ticketValue } : {}) },
        },
        signal,
      } as never)
      if (!response.ok) throw new ApiError('data status', response.status)
      return body as unknown as DataStatus
    },
    readProgress: async (signal) => {
      const { data: body, response } = await api.GET('/api/artifacts/{artifact_id}/data-progress', {
        params: { path: { artifact_id: id }, query: { version: showing! } },
        signal,
      } as never)
      if (!response.ok) throw new ApiError('data progress', response.status)
      return body as unknown as DataProgress
    },
    post: (message) => {
      postToFrame(message)
    },
  })
  const preparedNumbers = usePreparedNumbers(
    api,
    id,
    live.state,
    bootstrap.switches?.artifact_prepared_numbers === true,
    bootstrap.instance.brand || bootstrap.instance.name,
  )
  const liveRef = useRef(live.controller)
  liveRef.current = live.controller
  const presenceVersion = onPage ? pageVersion : showing
  const presence = usePresence(
    api,
    id,
    securityContext,
    presenceVersion,
    onPage && viewedPage ? viewedPage.id : null,
    enabled &&
      afterSecond &&
      !!data &&
      !trashed &&
      !comparing &&
      !!data.url &&
      presenceVersion !== null,
  )
  const watchedHead = useRef<number | null>(null)
  useEffect(() => {
    const next = presence.head
    if (next === null || next === watchedHead.current) return
    watchedHead.current = next
    if (head === null || next === head) return
    void queryClient.invalidateQueries({ queryKey: VIEWER_KEYS.artifact(id) })
    void queryClient.invalidateQueries({ queryKey: VIEWER_KEYS.versions(id) })
  }, [presence.head, head, id, queryClient])
  const presentingRef = useRef(presenting)
  presentingRef.current = presenting
  const legacyBridge = useRef<number | null>(null)
  useEffect(
    () => () => {
      if (legacyBridge.current !== null) window.clearTimeout(legacyBridge.current)
    },
    [],
  )
  useEffect(() => {
    const tell = () =>
      sendToFrame(frameRef.current, {
        type: 'pub-present-screen',
        full: !!document.fullscreenElement && document.fullscreenElement !== frameRef.current,
      })
    if (presenting) tell()
    document.addEventListener('fullscreenchange', tell)
    return () => document.removeEventListener('fullscreenchange', tell)
  }, [presenting])
  const bridgeSeen = useRef(false)
  const [designFallback, setDesignFallback] = useState(false)
  const pendingPresent = useRef<{
    req: string
    gen: number
    timer: number
    auto: boolean
  } | null>(null)
  const stopTimer = useRef<number | null>(null)
  const [stopStuck, setStopStuck] = useState(false)
  const clearPending = () => {
    if (pendingPresent.current) window.clearTimeout(pendingPresent.current.timer)
    pendingPresent.current = null
  }
  const askPresent = (opts: { auto: boolean; slide?: number | null }) => {
    clearPending()
    const req = requestId()
    const gen = frameGen.current
    const timer = window.setTimeout(() => {
      if (pendingPresent.current?.req === req) pendingPresent.current = null
    }, 2000)
    pendingPresent.current = { req, gen, timer, auto: opts.auto }
    postToFrame({
      type: 'pub-present',
      req,
      ...(opts.auto ? { auto: true } : { full: true }),
      ...(opts.slide ? { slide: opts.slide } : {}),
    })
    if (opts.auto) return
    setPresentMode('full')
    setPresenting(true)
  }
  const sendStop = () => {
    if (!bridgeSeen.current) return
    postToFrame({ type: 'pub-present-stop' })
    if (stopTimer.current !== null) window.clearTimeout(stopTimer.current)
    stopTimer.current = window.setTimeout(() => {
      stopTimer.current = null
      setStopStuck(true)
    }, 1500)
  }
  const leavePresenting = () => {
    clearPending()
    setPresenting(false)
    sendStop()
  }
  const onPresentState = (msg: Record<string, unknown>) => {
    const req = typeof msg.req === 'string' ? msg.req : null
    if (msg.active === true) {
      const waiting = pendingPresent.current
      if (waiting && req === waiting.req && waiting.gen === frameGen.current) {
        clearPending()
        if (!presentingRef.current) setPresentMode('window')
        setPresenting(true)
      }
      return
    }
    if (msg.active !== false) return
    if (req) {
      const waiting = pendingPresent.current
      if (waiting?.req !== req) return
      clearPending()
      if (!waiting.auto && waiting.gen === frameGen.current) setPresenting(false)
      return
    }
    if (stopTimer.current !== null) {
      window.clearTimeout(stopTimer.current)
      stopTimer.current = null
    }
    setStopStuck(false)
    if (presentingRef.current) setPresenting(false)
  }
  const [navigating, setNavigating] = useState(false)
  const [navConfirm, setNavConfirm] = useState<
    { kind: 'navigate'; request: NavigateRequest } | { kind: 'open'; url: string } | null
  >(null)
  useEffect(() => {
    const onShow = () => setNavigating(false)
    window.addEventListener('pageshow', onShow)
    return () => window.removeEventListener('pageshow', onShow)
  }, [])
  const navAt = useRef(0)
  const followLink = (request: NavigateRequest) => {
    if (!data) return
    const anchor = request.anchor
    const thread = anchor?.startsWith('rv-thread-') ? anchor.slice('rv-thread-'.length) : null
    const slide = anchor?.startsWith('present')
      ? (slideOf(Number(anchor.split('=')[1] ?? '1')) ?? 1)
      : null
    const section = anchor && !thread && !slide && SECTION_RE.test(anchor) ? anchor : null
    const listedPage = request.page
      ? (pageList.data ?? []).find((p) => p.id === request.page)
      : undefined
    const wantedPage = request.page
      ? (request.pageVersion ?? listedPage?.head_version ?? null)
      : null
    const inShown =
      request.share === data.share_id &&
      (request.page
        ? onPage &&
          shownPageRef.current === request.page &&
          wantedPage !== null &&
          wantedPage === pageVersion
        : !onPage && (request.version ?? head) === showing)
    if (presentingRef.current && !slide) {
      if (inShown && !thread) pageScroll.forgetResume()
      leavePresenting()
    }
    if (request.share !== data.share_id) {
      const path = trail.pending ? [] : trail.steps.map((step) => step.shareId)
      const spaces = spaceTrailFor(
        path,
        { shareId: data.share_id, isSpace: !!pageFlags?.is_space },
        request.share,
      )
      setNavigating(true)
      window.location.assign(openHref(request, spaces))
      return
    }
    if (thread) {
      focus(thread)
      setPanel('comments')
    }
    const inPlace = () => {
      if (slide) askPresent({ auto: true, slide })
      else if (section) postToFrame({ type: 'pub-anchor', anchor: section })
      else if (!thread) {
        const { pathname, search: query, hash } = window.location
        if (hash && !shellHash(hashKey(hash)) && sectionHash(hash))
          window.history.pushState(window.history.state, '', `${pathname}${query}`)
        postToFrame({ type: 'pub-top' })
      }
    }
    const keepSection = () => {
      if (!section) return
      const { pathname, search: query } = window.location
      window.history.replaceState(window.history.state, '', `${pathname}${query}#${section}`)
    }
    if (request.page) {
      if (inShown) {
        inPlace()
        return
      }
      if (slide) autoPresent.current = { slide }
      setNavigating(true)
      void router
        .navigate({
          to: '.',
          search: (prev: Record<string, unknown>) => ({
            ...prev,
            page: request.page,
            page_version: request.pageVersion ?? undefined,
          }),
          ...(section ? { hash: section } : {}),
        } as never)
        .finally(() => setNavigating(false))
      return
    }
    if (inShown) {
      inPlace()
      return
    }
    if (slide) autoPresent.current = { slide }
    keepSection()
    pick(request.version && request.version !== head ? request.version : null)
    setComparing(null)
    if (onPage) {
      setNavigating(true)
      void router
        .navigate({ href: `${homeHref()}${section ? `#${section}` : ''}` })
        .finally(() => setNavigating(false))
    }
  }
  const openApp = (url: string) => {
    const target = new URL(url)
    const here = window.location
    if (target.pathname === here.pathname && target.search === here.search) {
      const link = samePageLink(here.hash, target.hash, shellHash)
      if (link.kind === 'shell') {
        if (link.hash !== here.hash) here.hash = link.hash
      } else if (link.kind === 'section') {
        if (`#${link.anchor}` !== here.hash) here.hash = link.anchor
        else postToFrame({ type: 'pub-anchor', anchor: link.anchor })
      } else if (link.kind === 'clear') {
        window.history.pushState(null, '', `${here.pathname}${here.search}`)
        postToFrame({ type: 'pub-top' })
      }
      return
    }
    setNavigating(true)
    here.assign(url)
  }
  const onNavigate = (msg: Record<string, unknown>) => {
    const request = navigateRequest(msg as never)
    const url = request ? null : openRequest(msg as never, window.location.origin)
    if ((!request && !url) || navigating || navConfirm) return
    const now = Date.now()
    if (now - navAt.current < 1000) return
    const activation = userActivation()
    if (activation === 'inactive') return
    navAt.current = now
    if (activation === 'unknown')
      setNavConfirm(request ? { kind: 'navigate', request } : { kind: 'open', url: url! })
    else if (request) followLink(request)
    else openApp(url!)
  }
  const adoptedLoaded = useRef(false)
  onFrameLoad.current = (node) => {
    if (node !== frameRef.current) return
    const firstLoadOfAdopted = node === early?.iframe && !adoptedLoaded.current
    if (firstLoadOfAdopted) adoptedLoaded.current = true
    else {
      frameGen.current += 1
      bridgeSeen.current = false
      setDesignFallback(false)
      clearPending()
      if (presentingRef.current) setPresenting(false)
    }
    sendToFrame(node, { type: 'pub-nav-ready' })
    if (screen) sendToFrame(node, { type: 'pub-data-screen' })
    liveRef.current?.frameLoaded()
    settleFrame()
  }
  const askAuto = useRef(() => {})
  askAuto.current = () => {
    if (!autoPresent.current || head === null) return
    const slide = autoPresent.current.slide
    autoPresent.current = null
    askPresent({ auto: true, slide })
  }
  const bridgeRef = useRef<(msg: Record<string, unknown> & { type: string }) => boolean>(
    () => false,
  )
  bridgeRef.current = (msg) => {
    switch (msg.type) {
      case 'pub-bridge':
        bridgeSeen.current = true
        if (legacyBridge.current !== null) window.clearTimeout(legacyBridge.current)
        legacyBridge.current = null
        if (msg.ready === true) askAuto.current()
        else
          legacyBridge.current = window.setTimeout(() => {
            legacyBridge.current = null
            bridgeSeen.current = true
            askAuto.current()
          }, 800)
        return true
      case 'pub-data':
      case 'pub-data-progress':
      case 'pub-data-disconnected':
        liveRef.current?.hint(msg.type)
        return true
      case 'pub-design-fallback':
        setDesignFallback(true)
        return true
      case 'pub-present-state':
        onPresentState(msg)
        return true
      case 'pub-navigate':
      case 'pub-app-link':
        onNavigate(msg)
        return true
      default:
        return false
    }
  }
  const handedOver = useRef(false)
  useEffect(() => {
    if (!early || !adopted || handedOver.current) return
    handedOver.current = true
    const held = takeSnapshot(early)
    if (early.loaded && !adoptedLoaded.current) onFrameLoad.current(adopted)
    if (held.bridge) bridgeRef.current({ type: 'pub-bridge', ready: held.bridge.ready })
    if (held.ready) onFrameReady.current()
    if (held.fallback) bridgeRef.current({ type: 'pub-design-fallback' })
    if (held.hint) liveRef.current?.hint(held.hint)
  }, [early, adopted])
  useLayoutEffect(() => {
    if (!early) earlyFrame()?.dispose()
    else if (early.iframe && (data || artifact.isError)) early.dispose()
  })
  const pageUrl = (a: ArtifactView, pageId: string) =>
    `${String(a.url ?? '').replace(/\/+$/, '')}/pages/${encodeURIComponent(pageId)}`
  const shownUrl = (a: ArtifactView) => {
    const base = String(a.url ?? '').replace(/\/+$/, '')
    if (onPage && viewedPage)
      return `${pageUrl(a, viewedPage.id)}${search.page_version && pageVersion ? `/v/${pageVersion}` : ''}`
    return showing !== null && head !== null && showing !== head ? `${base}/v/${showing}` : base
  }
  const shareLinkVersion = (() => {
    const reader = versions.data?.readerVersion ?? head
    if (onPage || showing === null || reader === null || showing === reader || !data?.url)
      return null
    const newest = versionRows?.length ? Math.max(...versionRows.map((v) => v.number)) : reader
    const awaitingReview = versions.data?.readerVersion != null && showing > reader
    const url = awaitingReview ? null : versionLink(data.url, showing)
    return { showing, current: reader, currentIsNewest: newest <= reader, url }
  })()
  const newTabHref = () => {
    const params = new URLSearchParams(window.location.search)
    params.delete('edit')
    if (!onPage && showing !== null && showing !== data?.head_version)
      params.set('version', String(showing))
    params.set('standalone', '1')
    return `/artifacts/${encodeURIComponent(id)}?${params.toString()}`
  }
  const opensFullPage = fullPage === true && !standalone() && !bootstrap.framed && !editAsked
  const fullPageTarget = opensFullPage ? newTabHref() + window.location.hash : null
  useEffect(() => {
    if (fullPageTarget) window.location.replace(fullPageTarget)
  }, [fullPageTarget])
  const offerDecision = useOfferDecision(api, id)
  const outage = data !== undefined ? unreachable(artifact.error) : null
  const restartItems: NoteItem[] = outage
    ? [
        {
          id: 'restarting',
          tone: 'neutral',
          title:
            outage === 'restarting' ? `${brand} is restarting.` : `Can’t reach ${brand} right now.`,
          detail: 'You can keep typing. Wait to send until this goes away.',
        },
      ]
    : []
  const stopItems: NoteItem[] = stopStuck
    ? [
        {
          id: 'present-stop',
          tone: 'warn',
          title: 'The document may still be showing slides.',
          action: {
            label: 'Stop slides',
            onClick: () => {
              setStopStuck(false)
              sendStop()
            },
          },
        },
      ]
    : []
  const liveActions = {
    brand,
    onReload: reloadFrame,
    supportHref: bootstrap.instance.support?.find((part) => part.href)?.href ?? null,
  }
  const versionsCtx = {
    api,
    id,
    url: data?.url ?? null,
    manage,
    trashed,
    head,
    readerVersion: manage ? (versions.data?.readerVersion ?? null) : null,
    showing,
    versions: versionRows ?? [],
    onView: (n: number) => {
      viewVersion(n)
      setComparing(null)
      if (onPage) goHome()
    },
    onCompare: (from: number, to: number) => {
      setComparing({ from, to })
      if (onPage) goHome()
    },
  }
  const viewVersion = (n: number) => {
    if (wc.copy && !trashed && n === head) setPicked(n)
    else pick(n)
  }
  const framed = useRef<{ id: string; revision: number } | null>(null)
  const [frameSelecting, setFrameSelecting] = useState(false)
  const copyShown =
    !!wc.copy &&
    !onPage &&
    picked === null &&
    !comparing &&
    !trashed &&
    !embedTarget &&
    !(typed.editing && framed.current === null)
  copyShownRef.current = copyShown
  diffShownRef.current = diffShown
  if (!wc.copy || !copyShown) framed.current = null
  else if (
    framed.current?.id !== wc.copy.id ||
    (wc.copy.revision !== framed.current.revision && !typed.editing && !frameSelecting)
  )
    framed.current = { id: wc.copy.id, revision: wc.copy.revision }
  const frameRevision = framed.current?.revision ?? 0
  const copyNotice = () => {
    const copy = wc.copy
    if (!copy || trashed || onPage) return null
    if (!copyShown && !embedVisible)
      return picked !== null && picked === readersSee(copy) ? (
        <Note tone="neutral" action={{ label: 'Back to your changes', onClick: () => pick(null) }}>
          {`This is what readers see (v${picked}).`}
        </Note>
      ) : picked !== null ? (
        <Note
          tone="neutral"
          action={{ label: 'Back to unpublished changes', onClick: () => pick(null) }}
        >
          Unpublished changes are still saved.
        </Note>
      ) : null
    const newer = headOf(copy)
    const by = newer > copy.base_version ? (publisher(newer)?.who ?? 'Someone') : null
    return by ? (
      <Note tone="neutral">
        {`${by} published v${newer} since you started. Publishing will replace it. `}
        <ButtonInline color="link" onClick={() => setPicked(newer)}>
          {`See v${newer}`}
        </ButtonInline>
      </Note>
    ) : null
  }
  const allPanels: ViewerPanel[] = [
    {
      value: 'comments',
      label: 'Comments',
      count: comments.counts?.open || undefined,
      body:
        embedVisible && handle ? (
          handle.commentsBody
        ) : (
          <CommentsBody
            ctx={commentsCtx}
            state={comments}
            composer={
              head === null ? undefined : (
                <CommentComposer
                  state={comments}
                  head={head}
                  showing={showing}
                  trashed={trashed}
                  page={
                    viewedPage
                      ? { id: viewedPage.id, title: viewedPage.title, version: pageVersion }
                      : null
                  }
                  artifactId={id}
                  imagesEnabled={!!pageFlags?.knowledge_spaces_enabled}
                  owner={manage ? null : (viewer?.owner_name ?? '')}
                />
              )
            }
          />
        ),
    },
    {
      value: 'decisions',
      label: 'Decisions',
      body: (
        <DecisionsBody
          ctx={{
            api,
            id,
            canWrite: manage && !trashed,
            aiAvailable: viewer?.ai_available === true,
            versions: versionsCtx.versions.map((v) => v.number).sort((a, b) => b - a),
            head,
            pages: pageTitles,
          }}
        />
      ),
    },
    ...(brainArtifact && suggestionCount > 0
      ? [
          {
            value: BRAIN_SUGGESTIONS_PANEL,
            label: 'Suggested changes',
            count: suggestionCount,
            body: <BrainSuggestionsPanel api={api} artifactId={brainArtifact} />,
          },
        ]
      : []),
    ...(brainArtifact && sourceSid
      ? [{ value: SOURCE_PANEL, label: 'Source', body: <SourceCardPanel query={sourceCard} /> }]
      : []),
    ...(agnes.panel
      ? [
          classicOpen && embedTarget && handle?.classicBody
            ? {
                ...agnes.panel,
                body: (
                  <>
                    <div className="tw:self-start tw:pb-2">
                      <ButtonInline onClick={() => setClassicOpen(false)}>
                        <ChevronLeftIcon aria-hidden size={14} />
                        Back
                      </ButtonInline>
                    </div>
                    {handle.classicBody}
                  </>
                ),
                footer: undefined,
              }
            : agnes.panel,
        ]
      : []),
  ]

  const readingKey =
    showing === null
      ? ''
      : readingFrameKey(
          showing,
          highlight ? (changes?.compare?.from ?? null) : null,
          reloadTick,
          lang,
        )
  const preparedKey = early ? readingFrameKey(early.version, null, 0, early.lang) : null
  useEffect(() => {
    setSourceSid(null)
  }, [showing])
  useEffect(() => {
    if (brainArtifact) sendToFrame(frameRef.current, bpReport(brainSentences.data))
  }, [brainArtifact, brainSentences.data])
  const frameless =
    artifact.isError ||
    (!!data &&
      (trashed ||
        showing === null ||
        !data.url ||
        opensFullPage ||
        spaceHome.data?.home_mode === 'index'))
  useEffect(() => {
    if (frameless) settleFrame()
  }, [frameless])
  const here = useRef(false)
  useEffect(() => {
    here.current = true
    return () => {
      here.current = false
      queueMicrotask(() => {
        if (!here.current) settleFrame()
      })
    }
  }, [])

  const embedCanvas = (regular: () => ReactNode): ReactNode =>
    embedTarget ? (
      <>
        <div className={embedVisible ? 'viewer-embed tw:contents' : 'tw:hidden'}>
          <Suspense fallback={<StateView state="loading" message="Opening the editor" />}>
            <EmbeddedEditor
              key={embedTarget.id}
              client={api}
              workingCopyId={embedTarget.id}
              userId={String(bootstrap.user.id ?? '')}
              caret={embedTarget.caret}
              host={{
                agnesHeld: editorHeld,
                agnesBusy: agnes.busy,
                commentsOpen: panel === 'comments',
                changes: wc.kept
                  ? changeWords(changesOf(wc.kept).text, changesOf(wc.kept).formatting)
                  : null,
                onHandle: setHandle,
                onAgnes: askAgnes,
                onComments: () => setPanel('comments'),
                onPublished: (version) => {
                  if (version != null && wc.kept) {
                    agnesOutcomes.recordFates(turnFates(wc.kept, { published: version }))
                    noteOutcome(`Published as v${version}`)
                  }
                  setPicked(null)
                  void refresh().then(() => setShownHead(null))
                },
                onExit: (scrollTop) => {
                  scrollTo.current = scrollTop
                  setEmbed(null)
                  setHandle(null)
                  setClassicOpen(false)
                  void wc.query.refetch()
                },
                onLeave: (reason) => {
                  if (reason === 'discarded' && wc.kept) {
                    agnesOutcomes.recordFates(turnFates(wc.kept, 'discarded'))
                    noteOutcome('Changes discarded')
                  }
                  const left = embedTarget.id
                  setEmbed(null)
                  setHandle(null)
                  if (reason === 'fallback') goEditor(left, true)
                  else {
                    void wc.query.refetch()
                    void refresh()
                  }
                },
              }}
            />
          </Suspense>
        </div>
        {!embedVisible && regular()}
      </>
    ) : (
      regular()
    )
  const page: ArtifactViewerState['page'] = {
    query: outage ? { ...artifact, isError: false } : artifact,
    panel,
    onPanelChange: (next: string | null) => {
      if (narrow && next) setPhoneContents(false)
      setPanel(next)
    },
    lastPanel,
    leading: (a) =>
      hasContents
        ? {
            label: 'Contents',
            body:
              !contentsKnown && !flagsKnown ? (
                <StateView state="loading" message="Loading the contents…" />
              ) : (
                <Contents
                  api={api}
                  id={id}
                  title={a.title || 'Untitled artifact'}
                  url={a.url}
                  shareId={a.share_id}
                  isSpace={!navigationOff && !!pageFlags?.is_space}
                  trail={steps}
                  pageId={search.page}
                  changed={changedList.data ? isChanged : undefined}
                  spaces={spacesOn && !navigationOff}
                />
              ),
          }
        : null,
    leadingOpen: contentsOpen,
    pageScroll: pageScroll.active,
    onLeadingChange: setContentsOpen,
    presenting,
    onPresentingChange: (next: boolean) => {
      if (next) askPresent({ auto: false })
      else leavePresenting()
    },
    onPresentKey: (key: string) => postToFrame({ type: 'pub-present-key', key }),
    presentMode,
    presentNotes: () => <NoticeSlot items={heldItems(live.state, liveActions)} />,
    bar: (a) => ({
      back: (() => {
        const parent = navigationOff ? undefined : trail.crumbs.at(-1)
        const target = backTarget(
          visitAt(entry.index - 1),
          parent ?? { label: 'Artifacts', href: backHref() },
        )
        if (!target.back && !standalone()) return { label: target.label, href: target.href }
        return {
          label: target.label,
          onClick: () => {
            if (target.back) stepBackOut(window.location.pathname)
            else window.location.assign(target.href)
          },
        }
      })(),
      crumbs:
        trail.pending || navigationOff || (contentsOpen && barTight)
          ? undefined
          : onPage
            ? [...trail.crumbs, { label: a.title || 'Untitled artifact', href: homeHref() }]
            : trail.crumbs,
      lead: <Lead space={!!pageFlags?.is_space} />,
      title: onPage
        ? (viewedPage?.title ?? (pageMissing ? 'Page not found' : ''))
        : a.title || 'Untitled artifact',
      marks: narrow ? undefined : (
        <>
          {!onPage && (
            <VersionChip
              versions={versionRows ?? []}
              head={head}
              showing={showing}
              readerVersion={versionsCtx.readerVersion}
              fresh={!!changes && changes.items.length > 0}
              onPick={(n) => {
                viewVersion(n)
                setHighlight(false)
                setComparing(null)
              }}
              onCompare={(from, to) => setComparing({ from, to })}
              onAll={() => setSettings('pd-versions')}
              onCopyLink={(n) => {
                const link = versionLink(data?.url ?? null, n)
                if (link) void copyText(link, { copied: `Link to v${n} copied` })
              }}
            />
          )}
          <Marks
            artifact={a}
            sharing={!at(a.viewer?.level, 'owner') || trashed}
            reader={!at(a.viewer?.level, 'manage')}
            publicLinks={bootstrap.artifacts?.public_links !== false}
            instanceName={bootstrap.instance.name}
            designFallback={designFallback}
            space={!!pageFlags?.is_space}
            brain={
              a.brain_state === 'added' ? (
                <BrainArtifactMark domainLabel={a.brain_domain_label} />
              ) : undefined
            }
            data={
              <DataMark
                state={live.state}
                prepared={preparedNumbers.mark}
                onRefresh={() => void live.controller?.refresh()}
                onRetry={() => void live.controller?.read()}
              />
            }
            status={
              statusOn && at(a.viewer?.level, 'manage') && !trashed
                ? {
                    setStatus: (next) =>
                      next === 'final'
                        ? markFinalOpen([detailTarget(id, a)])
                        : void saveStatus({ status: next }).catch((e: unknown) =>
                            toast.error(humanError(e)),
                          ),
                    openReviewDate: () => setSettings('lifecycle'),
                    validUntil: a.expires_at ? validUntilDate(a.expires_at) : null,
                  }
                : undefined
            }
          />
        </>
      ),
      titleMenu: true,
      secondaryAction: <ReadingNow presence={presence} />,
      assistant: trashed ? undefined : agnes.on ? (
        <AskAgnesButton
          look="pill"
          label={brand}
          tooltip={agnesEdits ? 'Ask, or describe a change' : 'Ask about this page'}
          onClick={() => (panel === AGNES_PANEL ? setPanel(null) : openAgnes())}
        />
      ) : a.viewer?.ask_url ? (
        <AskAgnesButton
          look="pill"
          href={
            showing !== null && showing !== head
              ? `${a.viewer.ask_url}?v=${showing}`
              : a.viewer.ask_url
          }
          label={`Ask ${brand}`}
        />
      ) : undefined,
      tools: trashed ? undefined : (
        <>
          {a.viewer?.edit && !editInPlace && editToolShown(a.viewer.edit, agnes.on && !onPage) && (
            <EditTool
              edit={a.viewer.edit}
              artifactId={id}
              brand={brand}
              busy={openEditor.isPending}
              onEdit={startEdit}
              onReopen={reopenToEdit}
            />
          )}
          {a.url && !standalone() && (
            <IconButton
              label="Open full page in a new tab"
              tooltip="Full page · opens in a new tab"
              tooltipPlacement="bottom"
              variant="invisible"
              size="icon-sm"
              asChild
            >
              <AppLink href={newTabHref()} external externalMark={false}>
                <SquareArrowOutUpRight aria-hidden size={16} />
              </AppLink>
            </IconButton>
          )}
        </>
      ),
      panelEntry: {
        tab: 'comments',
        text: 'Comments',
        icon: <MessageSquare aria-hidden size={16} />,
        count: comments.counts?.open || undefined,
      },
      present: false,
      primaryAction: trashed ? (
        at(a.viewer?.level, 'manage') ? (
          <Button size="small" onClick={() => setDialog({ kind: 'confirm', action: 'restore' })}>
            Restore
          </Button>
        ) : undefined
      ) : at(a.viewer?.level, 'owner') || wcTools.node ? (
        <>
          {at(a.viewer?.level, 'owner') && (
            <ShareButton
              artifact={a}
              publicLinks={bootstrap.artifacts?.public_links !== false}
              instanceName={bootstrap.instance.name}
              onClick={() => setSharing(true)}
            />
          )}
          {wcTools.node && (
            <span className="record-bar__tools record-bar__wide record-bar__commit">
              {wcTools.node}
            </span>
          )}
        </>
      ) : undefined,
      menu: [
        ...(embedVisible && handle
          ? [
              ...handle.menu.filter((item) => !/^(Rename|Download)/.test(String(item.label))),
              ...(handle.classicBody
                ? [
                    {
                      label: 'Classic assistant',
                      onSelect: () => {
                        if (narrow) setPhoneContents(false)
                        setPanel(AGNES_PANEL)
                        setClassicOpen(true)
                      },
                    },
                  ]
                : []),
            ]
          : []),
        ...viewerMenu(a, a.viewer, {
          brand,
          learnedHref:
            brain && bootstrap.flags?.guards.brain_learned === true ? '/brain/learned' : undefined,
          narrow,
          xlsxVersion: showing,
          present:
            !comparing && head !== null && a.presentation !== 'off' && !hides.has('present')
              ? () => askPresent({ auto: false })
              : undefined,
          cursor: presence.roster
            ? presence.roster.visibility === 'visible'
              ? {
                  label: 'Hide my cursor',
                  onSelect: () => presence.choose('hidden'),
                  disabled: presence.busy,
                }
              : {
                  label: 'Show my cursor',
                  onSelect: () => presence.choose('visible'),
                  disabled: presence.busy,
                }
            : undefined,
          shownUrl: shownUrl(a),
          versionLink:
            !onPage && showing !== null && head !== null && showing !== head
              ? { number: showing, href: versionLink(a.url ?? null, showing) }
              : null,
          newTabHref: standalone() ? undefined : newTabHref(),
          presentUrl: onPage && viewedPage ? pageUrl(a, viewedPage.id) : a.url,
          printUrl: a.url ? `${shownUrl(a)}?reader=once` : null,
          chatHref:
            a.viewer?.may_start_chat && !a.viewer.ask_url && !onPage && !trashed && a.share_id
              ? `/chat?artifact=${encodeURIComponent(a.share_id)}`
              : null,
          editInMenu: editInPlace,
          edit: embedTarget
            ? undefined
            : editInPlace
              ? { label: 'Edit text', onSelect: startEdit, disabled: openEditor.isPending }
              : a.viewer?.edit && !editToolShown(a.viewer.edit, agnes.on && !onPage)
                ? undefined
                : a.viewer?.edit
                  ? editHref(a.viewer.edit, id)
                    ? { label: editLabel(a.viewer.edit, brand), href: editHref(a.viewer.edit, id)! }
                    : {
                        label: editLabel(a.viewer.edit, brand),
                        onSelect: a.viewer.edit.state === 'final' ? reopenToEdit : startEdit,
                      }
                  : undefined,
          settings: () => setSettings(at(a.viewer?.level, 'manage') ? 'pd-sheet' : 'pd-details'),
          offer:
            bootstrap.user.id && a.owner_user_id === bootstrap.user.id
              ? {
                  open: () => setOffering(true),
                  review: () => setSettings('pd-transfer'),
                  waiting: a.ownership_transfer?.status === 'pending',
                }
              : undefined,
          space: spacesOn
            ? { isSpace: !!pageFlags?.is_space, open: () => setSettings('pd-space') }
            : undefined,
          copy,
          watch: () => setWatching(true),
          rename: () => setDialog({ kind: 'rename' }),
          versions: () => setSettings('pd-versions'),
          status:
            statusOn &&
            narrow &&
            !pageFlags?.is_space &&
            (a.status === 'draft' || a.status === 'final')
              ? at(a.viewer?.level, 'manage')
                ? {
                    label: a.status === 'final' ? 'Status: Final' : 'Status: Draft',
                    items: [
                      a.status === 'final'
                        ? {
                            label: 'Reopen as draft',
                            onSelect: () =>
                              void saveStatus({ status: 'draft' }).catch((e: unknown) =>
                                toast.error(humanError(e)),
                              ),
                          }
                        : {
                            label: 'Mark as final',
                            onSelect: () => markFinalOpen([detailTarget(id, a)]),
                          },
                      { label: 'Set a review date…', onSelect: () => setSettings('lifecycle') },
                    ],
                  }
                : {
                    label: a.status === 'final' ? 'Status: Final' : 'Status: Draft',
                    disabled: true,
                    disabledReason: 'You need Editor access to change the status.',
                  }
              : undefined,
          removeFromBrain:
            a.brain_state === 'added' && a.can_remove_from_brain === true && !trashed
              ? () => void removeFromBrain()
              : undefined,
          rotate: () => setDialog({ kind: 'confirm', action: 'rotate' }),
          setPassword: () => setDialog({ kind: 'password' }),
          clearPassword: () => setDialog({ kind: 'confirm', action: 'clear-password' }),
          trash: () => setDialog({ kind: 'confirm', action: 'trash' }),
          purge: () => setDialog({ kind: 'confirm', action: 'purge' }),
        }),
      ],
    }),
    banners: (a) =>
      comparing ? null : (
        <>
          {copyNotice()}
          <NoticeSlot
            items={[
              ...offerItems(a.ownership_transfer, at(a.viewer?.level, 'owner'), offerDecision),
              ...(panel === BRAIN_SUGGESTIONS_PANEL
                ? []
                : suggestionsNotice(suggestionCount, () => setPanel(BRAIN_SUGGESTIONS_PANEL))),
              ...bannerItems({
                draftBar:
                  statusOn &&
                  !at(a.viewer?.level, 'manage') &&
                  a.status === 'draft' &&
                  a.viewer?.status_bars?.draft_mode === 'full'
                    ? `Draft · by ${a.viewer.owner_name || 'its author'}`
                    : null,
                trashed: trashed,
                showing: onPage ? head : showing,
                head: head,
                newest: versionRows?.length ? Math.max(...versionRows.map((v) => v.number)) : null,
                onBackToCurrent: () => pick(null),
                versionShut: versionBanner.shut,
                onDismissVersion: versionBanner.dismiss,
                published:
                  onPage || published === null || copyShown
                    ? null
                    : {
                        version: published,
                        by: publisher(published)?.who ?? null,
                        onShow: () => pick(null),
                      },
                onCompareOlder: (n) => head !== null && setComparing({ from: n, to: head }),
                changes: changesShut || onPage ? null : changes,
                highlight: highlight,
                onHighlight: setHighlight,
                onDismissChanges: () => setChangesShut(true),
                onOpenComments: () => setPanel('comments'),
                onCompare: (from, to) => setComparing({ from, to }),
                requests: requests.data ?? [],
                onDecide: (rid, decision) => decide.mutate({ id: rid, decision }),
                draftSavedAt:
                  !trashed &&
                  !onPage &&
                  !copyOnScreen &&
                  !embedTarget &&
                  a.viewer?.edit?.state === 'edit'
                    ? a.viewer.edit.draft_saved_at
                    : null,
                onContinueDraft: editInPlace ? startEdit : undefined,
                pageDraft:
                  !trashed && viewedPage && isChanged(viewedPage.id)
                    ? { title: viewedPage.title || 'this page', onContinue: startEdit }
                    : null,
                onDiscardDraft: () => setDialog({ kind: 'confirm', action: 'discard' }),
                checks: redesigned ? (spaceContext.data?.reach?.checks ?? []) : [],
                validUntil:
                  !statusOn || spaceContext.isPending
                    ? null
                    : validityNote(a, redesigned, a.viewer?.status_bars?.expiry_warning_days),
                onReviewData: at(a.viewer?.level, 'manage')
                  ? () => setSettings('pd-data')
                  : undefined,
                onReviewValidity: at(a.viewer?.level, 'manage')
                  ? () => setSettings('lifecycle')
                  : undefined,
              }),
              ...liveItems(live.state, liveActions),
              ...stopItems,
              ...cursorItems(presence),
            ]}
          />
        </>
      ),
    status: () =>
      restartItems.length ? (
        <NoticeSlot items={restartItems} />
      ) : narrow && wc.copy && !trashed && panel === null ? (
        wcTools.compact()
      ) : null,
    canvas: (a) =>
      embedCanvas(() =>
        opensFullPage ? (
          <StateView size="page" state="loading" message="Opening full page…" />
        ) : navigating ? (
          <StateView size="page" state="loading" message="Opening the link…" />
        ) : onPage && !trashed ? (
          viewedPage && pageVersion && a.url ? (
            <ArtifactFrame
              key={viewedPage.id}
              sandbox={READING_FRAME_SANDBOX}
              onFrame={pageScroll.track(frameFor.page)}
              fitHeight={pageScroll.height}
              bare
              title={`${viewedPage.title || 'Untitled page'}, a page of ${a.title || 'Untitled artifact'}`}
              seed={`${a.id}:${viewedPage.id}`}
              openHref={withLanguage(
                `${String(a.url).replace(/\/+$/, '')}/pages/${encodeURIComponent(viewedPage.id)}`,
                lang,
              )}
              accessHref={accessRequestHref(a.url)}
              loadKey={pageFrameKey(viewedPage.id, pageVersion, reloadTick, lang)}
              load={() =>
                embedSrc(api, { id: a.id, url: a.url }, pageVersion, null, {
                  pageId: viewedPage.id,
                  reading: true,
                  utm: campaign,
                  lang,
                  scheme,
                  hash: documentHash(window.location.hash),
                })
              }
            />
          ) : pageList.isError ? (
            <StateView
              size="page"
              state="failed"
              title="The page couldn’t be loaded"
              message="Check your connection and try again."
              action={
                <ButtonInline onClick={() => void pageList.refetch()}>Try again</ButtonInline>
              }
            />
          ) : pageMissing || (viewedPage && !pageVersion) ? (
            <StateView
              size="page"
              state="empty"
              title={pageMissing ? 'This page isn’t here' : 'Nothing published on this page yet'}
              message={
                pageMissing
                  ? 'It may have been moved or deleted.'
                  : 'It shows here once a version is published.'
              }
              action={
                <ButtonInline onClick={() => void router.navigate({ href: homeHref() })}>
                  Open {a.title || 'the home page'}
                </ButtonInline>
              }
            />
          ) : (
            <StateView size="page" state="loading" title="Loading the page…" />
          )
        ) : comparing && !trashed && a.url ? (
          <CompareView
            key={`${comparing.from}-${comparing.to}`}
            ctx={versionsCtx}
            pair={comparing}
            onClose={closeCompare}
          />
        ) : copyShown && wc.copy && a.url ? (
          <ArtifactFrame
            sandbox={READING_FRAME_SANDBOX}
            onFrame={frameFor.reading}
            bare
            title={`${a.title || 'Untitled artifact'}, unpublished changes`}
            seed={a.id}
            swap
            loadKey={`wc:${wc.copy.id}:${frameRevision}:${diffShown ? 'changes' : ''}:${reloadTick}`}
            load={() => {
              const copy = wc.copy
              if (!copy) return Promise.resolve(null)
              return wc.client
                .previewUrl(copy.id, copy.revision, diffShown ? 0 : null)
                .then((url) => `${url}${url.includes('?') ? '&' : '?'}pill=0`)
                .catch(() => null)
            }}
            note={
              <ChangePill
                shown={diffShown}
                count={changeCount ?? changesOf(wc.copy).text}
                formatting={changesOf(wc.copy).formatting}
                readers={readersSee(wc.copy)}
                liveData={(a.data_mode ?? 'none') !== 'none'}
                onToggle={() => setDiffShown((v) => !v)}
                onReaders={() => setPicked(readersSee(wc.copy!))}
                onStep={(dir) =>
                  frameRef.current?.contentWindow?.postMessage(
                    { type: 'agnes-embed-diff-step', dir },
                    '*',
                  )
                }
              />
            }
          />
        ) : !trashed &&
          showing !== null &&
          picked === null &&
          !arriving &&
          spaceHome.data?.home_mode === 'index' ? (
          <SpaceHome
            api={api}
            id={id}
            shareId={a.share_id}
            trail={trail.pending ? null : trail.steps.map((s) => s.shareId)}
            first={spaceHome.data}
            q={search.q}
            summary={a.head_summary}
            onSettings={at(a.viewer?.level, 'manage') ? () => setSettings('pd-space') : undefined}
            staticPreviews={bootstrap.artifacts?.static_previews === true}
          />
        ) : arriving && !trashed ? (
          <StateView size="page" state="loading" title="Loading the version…" />
        ) : trashed || showing === null || !a.url ? (
          <StateView
            size="page"
            state="empty"
            title={trashed ? 'Hidden while it’s in the trash' : 'Nothing published yet'}
            message={
              trashed
                ? at(a.viewer?.level, 'manage')
                  ? 'Restore it to show it here and at its link again.'
                  : 'The owner or an editor can restore it.'
                : 'The first version shows here once it’s published.'
            }
          />
        ) : (
          <ArtifactFrame
            sandbox={READING_FRAME_SANDBOX}
            bare
            title={`${a.title || 'Untitled artifact'}, version ${showing}`}
            seed={a.id}
            openHref={a.url ? withLanguage(a.url, lang) : a.url}
            accessHref={accessRequestHref(a.url)}
            loadKey={readingKey}
            onFrame={pageScroll.track(frameFor.reading)}
            fitHeight={pageScroll.height}
            prepared={readingKey === preparedKey ? prepared : null}
            overlay={
              brainArtifact && bpMarks ? (
                <SourceNoteLayer
                  feed={scrollFeed}
                  marks={bpMarks.marks}
                  edge={bpMarks.edge}
                  active={panel === SOURCE_PANEL ? sourceSid : null}
                  onOpen={openSource}
                />
              ) : undefined
            }
            onState={(next) => {
              if (next === 'blocked' || next === 'failed') settleFrame()
            }}
            load={() =>
              embedSrc(
                api,
                { id: a.id, url: a.url },
                showing,
                highlight && showing === head ? (changes?.compare?.from ?? null) : null,
                {
                  reading: true,
                  utm: campaign,
                  lang,
                  scheme,
                  hash: documentHash(window.location.hash),
                  onTicket: (value) => setTicket({ key: `${showing}`, value }),
                },
              )
            }
          />
        ),
      ),
    panels: () => allPanels.filter((p) => (p.value === AGNES_PANEL) === (panel === AGNES_PANEL)),
  }

  const overlays = data ? (
    <>
      {wcTools.dialogs}
      {markFinal.element}
      {preparedNumbers.dialog}
      <EmbedPlayerDialog player={player} />
      {navConfirm && (
        <ConfirmAction
          open
          tone="primary"
          title="Open this link?"
          body={
            navConfirm.kind === 'open'
              ? `The document asks to open another page of ${brand} here.`
              : navConfirm.request.share !== data.share_id
                ? 'The document asks to open another artifact here.'
                : navConfirm.request.page
                  ? 'The document asks to open one of its Pages here.'
                  : navConfirm.request.version
                    ? `The document asks to open version ${navConfirm.request.version} here.`
                    : 'The document asks to open its first page here.'
          }
          confirmLabel="Open"
          busy={false}
          onCancel={() => setNavConfirm(null)}
          onConfirm={() => {
            const intent = navConfirm
            setNavConfirm(null)
            if (intent.kind === 'open') openApp(intent.url)
            else followLink(intent.request)
          }}
        />
      )}
      {dialog?.kind === 'confirm' && (
        <ConfirmDialog
          action={dialog.action}
          busy={busy}
          error={error}
          onCancel={() => {
            act.reset()
            setDialog(null)
          }}
          onConfirm={() => act.mutate({ kind: dialog.action, ...confirmCalls[dialog.action] })}
        />
      )}
      {dialog?.kind === 'passage-link' && (
        <PassageLinkDialog url={dialog.url} onClose={() => setDialog(null)} />
      )}
      {dialog?.kind === 'rename' && (
        <TextDialog
          title="Rename artifact"
          label="Title"
          initial={data.title ?? ''}
          submitLabel="Rename"
          busy={busy}
          error={error}
          onCancel={() => {
            act.reset()
            setDialog(null)
          }}
          onSubmit={(title) =>
            act.mutate({ kind: 'rename', call: () => client.rename(title), done: 'Renamed' })
          }
        />
      )}
      {dialog?.kind === 'password' && (
        <TextDialog
          title={data.has_password ? 'Change the password' : 'Set a password'}
          label="Password readers must enter to open the link"
          password
          submitLabel="Save"
          busy={busy}
          error={error}
          onCancel={() => {
            act.reset()
            setDialog(null)
          }}
          onSubmit={(password) =>
            act.mutate({
              kind: 'password',
              call: () => client.setPassword(password),
              done: 'Password set',
            })
          }
        />
      )}
      {sharing && (
        <WithShareOwnership
          api={api}
          artifactId={id}
          me={bootstrap.user.id ? String(bootstrap.user.id) : null}
          ownerId={data.owner_user_id}
          offer={data.ownership_transfer}
          canOffer={!trashed && !!bootstrap.user.id && data.owner_user_id === bootstrap.user.id}
          brand={bootstrap.instance.name}
        >
          {(ownership) => (
            <ShareDialog
              api={api}
              request={{
                resourceType: 'artifact',
                resourceId: id,
                title: data.title || 'Untitled artifact',
                editPeople: true,
                linkUrl: data.share_url ?? data.url ?? null,
                linkPassword: Boolean(data.has_password),
                publicLinks: bootstrap.artifacts?.public_links !== false,
                linkOwner: {
                  name: data.viewer?.owner_name ?? '',
                  you: !!bootstrap.user.id && data.owner_user_id === bootstrap.user.id,
                },
                linkTitle: data.title || 'Untitled artifact',
                linkVersion: shareLinkVersion,
              }}
              extraDirty={shareExtraDirty}
              ownership={ownership}
              findPeople={detailClient.searchPeople}
              owner={
                data.viewer?.owner_name
                  ? {
                      name: data.viewer.owner_name,
                      you: !!bootstrap.user.id && data.owner_user_id === bootstrap.user.id,
                    }
                  : undefined
              }
              lead={
                at(data.viewer?.level, 'manage')
                  ? (controls) => (
                      <ShareRequests client={detailClient} artifactId={id} controls={controls} />
                    )
                  : undefined
              }
              draftNote={shareGuestDraft ? 'Guest invitation not sent yet.' : undefined}
              onClose={() => {
                setShareExtraDirty(false)
                setShareGuestDraft(false)
                setSharing(false)
              }}
              onDeclinesSeen={() => undefined}
              onSaved={() => void refresh()}
              extra={(people) => (
                <AccessExtras
                  client={detailClient}
                  artifact={data}
                  brand={bootstrap.instance.name}
                  publicLinks={bootstrap.artifacts?.public_links !== false}
                  people={people}
                  onDirtyChange={setShareExtraDirty}
                  guests={viewerGuestsEnabled(spaceContext.data, data.viewer?.level, trashed)}
                  onGuestDraftChange={setShareGuestDraft}
                />
              )}
            />
          )}
        </WithShareOwnership>
      )}
      {guestsOpen && (
        <GuestsDialog client={detailClient} artifactId={id} onClose={() => setGuestsOpen(false)} />
      )}
      {settings && !(settings === 'pd-access' && !viewer) && (
        <SettingsSheet
          api={api}
          id={id}
          me={bootstrap.user.id}
          target={settings}
          onClose={closeSheet}
          canManage={manage}
          spacePath={trail.steps.map((s) => s.shareId)}
          page={search.page}
          onShare={() => setSharing(true)}
          onGuests={
            viewerGuestsEnabled(spaceContext.data, viewer?.level, trashed) &&
            !at(viewer?.level, 'owner')
              ? () => setGuestsOpen(true)
              : undefined
          }
          ownership={{
            rename: () => setDialog({ kind: 'rename' }),
            rotate: () => setDialog({ kind: 'confirm', action: 'rotate' }),
            setPassword: () => setDialog({ kind: 'password' }),
            clearPassword: () => setDialog({ kind: 'confirm', action: 'clear-password' }),
            trash: () => setDialog({ kind: 'confirm', action: 'trash' }),
            restore: () => setDialog({ kind: 'confirm', action: 'restore' }),
            purge: () => setDialog({ kind: 'confirm', action: 'purge' }),
          }}
          details={
            data
              ? {
                  api,
                  artifact: data,
                  viewer,
                  manage,
                  head,
                  statusOn,
                  onShowDecisions: () => {
                    closeSheet()
                    setPanel('decisions')
                  },
                }
              : undefined
          }
          versions={{
            ctx: {
              ...versionsCtx,
              onView: (n: number) => {
                versionsCtx.onView(n)
                closeSheet()
              },
              onCompare: (from: number, to: number) => {
                versionsCtx.onCompare(from, to)
                closeSheet()
              },
            },
            count: versionsCtx.versions.length,
            head,
          }}
        />
      )}

      {offering && (
        <TransferDialog
          api={api}
          artifactId={id}
          ownerId={data.owner_user_id}
          open
          onClose={() => setOffering(false)}
          facts={{ brand: bootstrap.instance.name }}
        />
      )}

      <WatchChannelDialog
        open={watching}
        quick
        onOpenChange={setWatching}
        client={api}
        agentProfiles={bootstrap.flags?.guards.agent_profiles !== false}
        canManage={manage}
        statusEvents={statusOn}
        artifact={{ id, title: data.title || 'Untitled artifact' }}
        onWatched={() => toast.success('Watching')}
      />
    </>
  ) : null

  return { page, overlays }
}

const OUTAGE_POLL_MS = 5_000

function unreachable(error: unknown): 'restarting' | 'offline' | null {
  if (error instanceof TypeError && /fetch|network|load failed/i.test(error.message))
    return 'offline'
  return error instanceof ApiError && [502, 503, 504].includes(error.status) ? 'restarting' : null
}

export function ViewerUnavailable({ back = true }: { back?: boolean }) {
  return (
    <StateView
      size="page"
      state="not_found"
      title="This artifact isn’t available to you"
      message="It may have been deleted, or you may not have access. Ask the person who shared it with you."
      action={
        !back ? undefined : standalone() ? (
          <Button variant="secondary" onClick={() => window.location.assign(backHref())}>
            Back to Artifacts
          </Button>
        ) : (
          <Button asChild variant="secondary">
            <AppLink href={backHref()}>Back to Artifacts</AppLink>
          </Button>
        )
      }
    />
  )
}

export function ViewerFailed() {
  return (
    <StateView
      size="page"
      state="failed"
      message="This artifact couldn’t be loaded."
      action={
        <Button variant="secondary" onClick={() => window.location.reload()}>
          Try again
        </Button>
      }
    />
  )
}

const EXPIRY_WARNING_DAYS = 14

function validityNote(
  a: {
    status?: string | null
    expires_at?: string | null
    effective_expiry_reminder_days?: number | null
  },
  redesigned: boolean,
  warningDays?: number | null,
): { date: string; ended: boolean } | null {
  if (a.status === 'trashed' || !a.expires_at) return null
  if (!redesigned && a.status !== 'final') return null
  const expires = Date.parse(a.expires_at)
  if (!Number.isFinite(expires)) return null
  const remaining = expires - Date.now()
  const days = redesigned
    ? (a.effective_expiry_reminder_days ?? 0)
    : (warningDays ?? EXPIRY_WARNING_DAYS)
  if (remaining > days * 86_400_000) return null
  return { date: validUntilDate(a.expires_at), ended: remaining <= 0 }
}

function locked(a: ArtifactView): boolean {
  return !at(a.viewer?.level, 'manage') && a.has_password === true && a.visibility === 'public'
}

function savedWord(status: SaveStatus): string {
  if (status.state === 'saved') return 'Saved'
  if (status.state === 'saving' || (status.state === 'unsaved' && !status.message)) return 'Saving…'
  return statusWord(status)
}

const EDIT_HINT_KEY = 'artifact-viewer:edit-peek-hint-seen'

type EditHintKind = 'html' | 'markdown'

function editHintSeen(kind: EditHintKind): boolean {
  try {
    return window.localStorage.getItem(`${EDIT_HINT_KEY}:${kind}`) === '1'
  } catch {
    return false
  }
}
