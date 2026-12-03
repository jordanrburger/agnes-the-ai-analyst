import { Button, Collapsible } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter, useRouterState } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  ConfirmAction,
  FactList,
  ListRow,
  LongList,
  UrlTabs,
  matchesAllTerms,
  type Fact,
  StateView,
  Note,
  Timestamp,
  type DetailSection,
  TagChip,
  type DetailPageProps,
  type OverflowMenuItem,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { copyText } from '../../patterns/useCopy'
import { copiedLinkMessage } from '../share-dialog/copiedLink'
import { byUrgency, type NoteItem } from '../../patterns/Note'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { abilities, confirmCopy, type ConfirmKind } from './actions'
import {
  artifactDetailApi,
  KEYS,
  type ArtifactDetail,
  type ArtifactDetailApi,
  type PageContext,
} from './api'
import { AccessRequestsSection } from './AccessRequestsSection'
import { AccessBody } from './AccessBody'
import { AccessSection } from './AccessSection'
import { GuestsSection } from './GuestsSection'
import { AnalyticsSection } from './AnalyticsSection'
import { CommentsSection } from './CommentsSection'
import { CommentRules } from './CommentRules'
import { CompareDialog } from './CompareDialog'
import { DataSection } from './DataSection'
import { dataMeta, isDataMode } from './data'
import { DecisionsSection } from './DecisionsSection'
import { PagesSection } from './PagesSection'
import { SpaceSection } from './SpaceSection'
import { SpaceContext } from './SpaceContext'
import { KnowledgeSection } from './KnowledgeSection'
import { NearbySection } from './NearbySection'
import { NEARBY_LIMIT, isNearbyOff, nearbyOn } from '../nearby/nearby'
import { LabelsSection } from './LabelsSection'
import {
  accessMeta,
  atLeast,
  isTrashed,
  spacePath,
  spaceManageHref,
  spaceReaderHref,
  spaceViewHints,
  listHref,
  metaLine,
  retainedSectionOpen,
  shareLinks,
  topicHref,
} from './model'
import {
  MIN_LINK_PASSWORD_LENGTH,
  changedRules,
  rulesOf,
  rulesSummary,
  serverMessage,
} from './access'
import { useParentSpacesQuery, useSpaceMembersQuery } from './spaceQueries'
import { spaceSummary } from './spaceSummary'
import { ReachCard } from './ReachCard'
import { useRecordOpen } from './recentlyOpened'
import { SharingEditor } from './SharingEditor'
import { ArtifactShareDialog } from './ArtifactShareDialog'
import { SharingSummary } from './SharingSummary'
import { useArtifactSharing } from './useArtifactSharing'
import { ShareLinks } from './ShareLinks'
import { artifactStatusFact, validUntilDate } from './settings'
import { useFocusOnHash } from './useFocusOnHash'
import { useSettingsSections } from './useSettingsSections'
import { detailTarget } from '../artifact-brain/types'
import { SummarySection } from './SummarySection'
import { TextPromptDialog } from './TextPromptDialog'
import { TransferSection } from './TransferSection'
import { OfferBanner } from '../ownership-transfer/OfferBanner'
import { OwnerTransferControl } from '../ownership-transfer/OwnerTransferControl'
import { VersionsSection } from './VersionsSection'
import { WatchSection } from './WatchSection'
import { WebhooksSection } from './WebhooksSection'
import { pluralize } from '../../patterns/pluralize'
import { humanError } from '../../api/errorMessages'
import { sheetEditorPath } from '../artifact-sheet/api'
import { isSheetArtifact, sheetEditState } from '../artifact-sheet/sheetArtifact'
import { CUT_LINK_HINT } from '../artifact-access/cutLink'

export interface ArtifactPage {
  artifact: ArtifactDetail
  context: PageContext
}

export interface ArtifactDetailSearch {
  return?: string
  edit?: boolean
  version?: number
  page_version?: number
  page?: string
  view?: 'overview' | 'connections' | 'settings'
  space?: string
  space_path?: string
  space_position?: string
  space_offset?: string
  space_limit?: string
  space_q?: string
  q?: string
  decisions_q?: string
  pages_q?: string
  space_items_q?: string
  related_q?: string
  references_q?: string
  referenced_by_q?: string
}

type Prompt = 'rename' | 'password' | null

const copy = (text: string) =>
  copyText(text, {
    copied: 'Link copied',
    failed: 'Could not copy — select and copy manually',
  })

const JINJA_SECTION_KEYS: Readonly<Record<string, string>> = {
  'pd-reach': 'artifact-reach',
  'pd-access': 'artifact-access',
  'pd-tags': 'artifact-tags',
  'pd-summary': 'artifact-summary',
  'pd-versions': 'artifact-versions',
  'pd-decisions': 'artifact-decisions',
  'pd-comments-section': 'artifact-comments',
  'pd-connections-section': 'artifact-connections',
  'pd-links': 'artifact-links',
  lifecycle: 'artifact-settings',
  'pd-readers': 'artifact-readers',
  'pd-chat': 'artifact-chat',
  'pd-data': 'artifact-data',
  'pd-analytics': 'artifact-analytics',
  'pd-notifications': 'artifact-notifications',
  'pd-transfer': 'artifact-transfer',
}

const dataModeOf = (panel: { settings?: { data_mode: string } | null }) => {
  const mode = panel.settings?.data_mode
  return isDataMode(mode) ? mode : 'none'
}

const subscriptionsMeta = (hooks?: readonly unknown[], watching?: readonly unknown[]) =>
  hooks && watching ? pluralize(hooks.length + watching.length, 'webhook') : undefined

const watchMeta = (watching?: readonly unknown[]) =>
  watching ? (watching.length > 0 ? 'Watching' : 'Not watching') : undefined

const DECISIONS_ANCHOR = 'pd-decisions'
const CONNECTION_SECTIONS = new Set([
  'pd-space',
  'pd-pages',
  'pd-connections-section',
  'pd-nearby',
  'pd-organization',
])
const OVERVIEW_SECTIONS = new Set([
  'pd-summary',
  'pd-comments-section',
  'pd-decisions',
  'pd-versions',
  'pd-analytics',
  'pd-work-history',
])
const SETTINGS_SECTIONS = new Set([
  'pd-access',
  'pd-sharing-controls',
  'pd-comment-settings',
  'access-requests',
  'pd-reader-experience',
  'pd-readers',
  'pd-chat',
  'lifecycle',
  'pd-data',
  'pd-notifications',
  'pd-links',
  'pd-transfer',
  'pd-maintenance',
  'pd-integrations',
])
const sectionView = (id: string): ArtifactDetailSearch['view'] =>
  CONNECTION_SECTIONS.has(id)
    ? 'connections'
    : OVERVIEW_SECTIONS.has(id)
      ? 'overview'
      : SETTINGS_SECTIONS.has(id)
        ? 'settings'
        : undefined
const NEARBY_SECTION = 'pd-nearby'

const sectionContainer = (id: string) =>
  (
    {
      'pd-sharing-controls': 'pd-access',
      'pd-comment-settings': 'pd-access',
      'access-requests': 'pd-access',
      'pd-transfer': 'pd-maintenance',
      'pd-reader-experience': 'pd-readers',
      'pd-work-history': 'pd-versions',
      'pd-organization': 'pd-connections-section',
      'pd-integrations': 'pd-notifications',
    } as Record<string, string>
  )[id] ?? id
const roleName = (level: string) =>
  (
    {
      read: 'Reader',
      contribute: 'Commenter',
      manage: 'Editor',
      owner: 'Owner',
      admin: 'Admin',
    } as Record<string, string>
  )[level] ?? level

export function useArtifactDetailPage(
  api: ApiClient,
  artifactId: string,
  search: ArtifactDetailSearch,
  brand: string,
  instanceName: string,
  agentProfiles: boolean,
  sheetsEnabled: boolean,
  enabled = true,
  statusOn = true,
): DetailPageProps<ArtifactPage> {
  const client = useMemo(() => artifactDetailApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const page = useQuery({
    queryKey: KEYS.detail(artifactId),
    queryFn: async (): Promise<ArtifactPage> => {
      const [artifact, context] = await Promise.all([
        client.detail(artifactId),
        client.context(artifactId),
      ])
      return { artifact, context }
    },
    enabled,
  })
  const navigationKey = useRouterState({
    select: (state) => state.location.state.__TSR_key ?? state.location.href,
  })
  useRecordOpen(artifactId, navigationKey, page.isSuccess, client.opened)
  const panelMode = page.data?.context.data_panel
    ? dataModeOf(page.data.context.data_panel)
    : 'none'
  const dataManifest = useQuery({
    queryKey: KEYS.data(artifactId),
    queryFn: () => client.data(artifactId),
    enabled: panelMode === 'shared',
  })
  const dataReview = useQuery({
    queryKey: KEYS.codeReview(artifactId),
    queryFn: () => client.codeReview(artifactId),
    enabled: panelMode === 'viewer',
  })
  useFocusOnHash()
  const navigationEnabled = Boolean(
    page.data?.context.knowledge_spaces_enabled && page.data?.context.space_reader_enabled,
  )
  const requestedPath = spacePath(search.space, search.space_path, page.data?.artifact.share_id)
  const ancestors = useQuery({
    queryKey: ['artifact-detail', artifactId, 'space-path', requestedPath.join(',')],
    enabled: navigationEnabled && requestedPath.length > 0,
    queryFn: async () => {
      const result: Awaited<ReturnType<ArtifactDetailApi['spaces']>>['data'] = []
      let childId = artifactId
      for (const shareId of [...requestedPath].reverse()) {
        try {
          const parents = await client.spaces(childId)
          const parent = parents.data.find((item) => item.share_id === shareId)
          if (!parent) break
          result.unshift(parent)
          childId = parent.id
        } catch {
          break
        }
      }
      return result
    },
  })
  const contextPending = navigationEnabled && requestedPath.length > 0 && ancestors.isPending
  const spacesShown =
    page.data !== undefined &&
    Boolean(page.data.context.knowledge_spaces_enabled) &&
    !isTrashed(page.data.artifact) &&
    !contextPending
  const isSpace = Boolean(page.data?.context.is_space)
  const parentSpaces = useParentSpacesQuery(client, artifactId, spacesShown)
  const spaceMembers = useSpaceMembersQuery(client, artifactId, spacesShown && isSpace)
  const spacesMeta =
    spacesShown && parentSpaces.data && (!isSpace || spaceMembers.data)
      ? spaceSummary(parentSpaces.data, isSpace ? (spaceMembers.data ?? null) : null)
      : undefined
  const activeAncestors = navigationEnabled ? (ancestors.data ?? []) : []
  const activePath = activeAncestors.map((parent) => parent.share_id!)
  const viewHints = spaceViewHints({ ...search })
  const contextualReaderUrl = (url: string | null | undefined) =>
    navigationEnabled
      ? spaceReaderHref(url, page.data?.artifact.url, activePath.at(-1), activePath, viewHints)
      : url
  const pageTitle = page.data?.artifact.title
  useEffect(() => {
    if (pageTitle) document.title = `${pageTitle} — Artifacts — ${instanceName}`
  }, [pageTitle, instanceName])
  const versions = useQuery({
    queryKey: KEYS.versions(artifactId),
    queryFn: () => client.versions(artifactId),
    enabled,
  })
  const decisions = useQuery({
    queryKey: KEYS.decisions(artifactId),
    queryFn: () => client.decisions(artifactId),
    enabled,
  })
  const owner = page.data ? atLeast(page.data.context.level, 'owner') : false
  const requests = useQuery({
    queryKey: KEYS.accessRequests(artifactId),
    queryFn: () => client.accessRequests(artifactId),
    enabled: owner,
  })
  const manager = page.data ? atLeast(page.data.context.level, 'manage') : false
  const reads = useQuery({
    queryKey: KEYS.reads(artifactId),
    queryFn: () => client.reads(artifactId),
    enabled: manager,
  })
  const webhooks = useQuery({
    queryKey: KEYS.webhooks(artifactId),
    queryFn: () => client.webhooks(artifactId),
    enabled: manager,
  })
  const watches = useQuery({
    queryKey: KEYS.watches(artifactId),
    queryFn: () => client.watches(artifactId),
    enabled: page.data !== undefined,
  })
  const redesigned = Boolean(page.data?.context.settings_redesign_enabled)
  const inlineSharing = redesigned && owner && page.data?.artifact.status !== 'trashed'
  const sharing = useArtifactSharing({
    client,
    brand: instanceName,
    artifact: page.data?.artifact,
    context: page.data?.context,
    enabled: inlineSharing,
  })
  const settings = useSettingsSections(
    api,
    client,
    artifactId,
    redesigned,
    Boolean(page.data?.context.is_owner),
    agentProfiles,
    statusOn,
  )
  const router = useRouter()
  const markAsked = useRef(new URLSearchParams(window.location.search).get('mark') === 'final')
  const openMarkFinal = settings.openMarkFinal
  useEffect(() => {
    if (!markAsked.current || !page.data) return
    markAsked.current = false
    const params = new URLSearchParams(window.location.search)
    params.delete('mark')
    const query = params.toString()
    router.history.replace(
      `${window.location.pathname}${query ? `?${query}` : ''}${window.location.hash}`,
    )
    const { artifact, context } = page.data
    const can = abilities(artifact, context)
    if (artifact.status !== 'draft' || !can.manage || can.trashed) return
    openMarkFinal([detailTarget(artifact.id, artifact)])
  }, [page.data, router, openMarkFinal])
  const [confirm, setConfirm] = useState<ConfirmKind | null>(null)
  const [prompt, setPrompt] = useState<Prompt>(null)
  const [compare, setCompare] = useState<[number, number] | null>(null)
  const [shareOpen, setShareOpen] = useState(false)
  const [problem, setProblem] = useState<string | undefined>()
  const [commentRulesDirty, setCommentRulesDirty] = useState(false)
  const [dataDirty, setDataDirty] = useState(false)
  const [personalOpen, setPersonalOpen] = useState(false)
  const [sectionOpen, setSectionOpen] = useState<Record<string, boolean>>({})
  const nearbyEnabled = useMemo(() => nearbyOn(), [])
  const locationHash = useRouterState({ select: (state) => state.location.hash })
  const nearbyOpen =
    retainedSectionOpen(sectionOpen, NEARBY_SECTION, window.location.hash.slice(1)) === true
  const nearby = useQuery({
    queryKey: KEYS.nearby(artifactId),
    queryFn: () => client.nearby(artifactId, NEARBY_LIMIT),
    enabled: nearbyEnabled && nearbyOpen,
    retry: (count, error) => !isNearbyOff(error) && count < 1,
  })
  const nearbyShown = nearbyEnabled && !isNearbyOff(nearby.error)
  const openSection = (anchor: string) => {
    setSectionOpen((current) => ({ ...current, [sectionContainer(anchor)]: true }))
    void navigate({
      to: '.',
      search: (prev) => ({ ...prev, view: sectionView(anchor) ?? activeView }),
      hash: anchor,
      resetScroll: false,
    })
  }
  const activeView = search.view ?? sectionView(window.location.hash.slice(1)) ?? 'overview'
  useEffect(() => {
    if (!redesigned) return
    const reveal = () => {
      const anchor = window.location.hash.slice(1)
      if (
        anchor === 'pd-tags' ||
        anchor === 'pd-watch' ||
        (anchor === 'pd-notifications' && !manager)
      )
        setPersonalOpen(true)
      const view = sectionView(anchor)
      if (!view) return
      setSectionOpen((current) => ({ ...current, [sectionContainer(anchor)]: true }))
      const params = new URLSearchParams(window.location.search)
      if (params.get('view') === view) return
      params.set('view', view)
      void navigate({
        href: `${window.location.pathname}?${params.toString()}${window.location.hash}`,
        replace: true,
        resetScroll: false,
        hashScrollIntoView: true,
      })
    }
    reveal()
    window.addEventListener('hashchange', reveal)
    return () => window.removeEventListener('hashchange', reveal)
  }, [redesigned, artifactId, navigate, locationHash, manager])
  const quickShare = Boolean(page.data?.context.quick_share_enabled)
  useEffect(() => {
    if ((locationHash !== 'share' && locationHash !== 'pd-share') || !page.data) return
    if (quickShare && owner && page.data.artifact.status !== 'trashed') {
      setShareOpen(true)
      void navigate({
        href: `${window.location.pathname}${window.location.search}`,
        replace: true,
        resetScroll: false,
      })
    } else
      void navigate({
        href: `${window.location.pathname}${window.location.search}#pd-access`,
        replace: true,
        resetScroll: false,
        hashScrollIntoView: true,
      })
  }, [locationHash, quickShare, owner, page.data, navigate])
  const [decisionFocus, setDecisionFocus] = useState<{ id: string; at: number } | null>(null)

  const showDecision = (id: string) => {
    if (redesigned) openSection(DECISIONS_ANCHOR)
    else if (window.location.hash === `#${DECISIONS_ANCHOR}`)
      window.dispatchEvent(new HashChangeEvent('hashchange'))
    else window.location.hash = DECISIONS_ANCHOR
    window.setTimeout(() => setDecisionFocus({ id, at: Date.now() }))
  }

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
    void queryClient.invalidateQueries({ queryKey: KEYS.versions(artifactId) })
    void queryClient.invalidateQueries({ queryKey: KEYS.decisions(artifactId) })
    void queryClient.invalidateQueries({ queryKey: KEYS.graph(artifactId) })
  }
  const copyArtifactLink = async (url: string) => {
    if (!inlineSharing) return copy(url)
    await copyText(url, {
      copied: copiedLinkMessage(sharing.savedSummary, sharing.dirty),
      failed: 'Could not copy — select and copy manually',
    })
  }

  const run = useMutation({
    mutationFn: async (kind: ConfirmKind) => {
      if (typeof kind === 'object')
        return kind.kind === 'make-current'
          ? client.makeCurrent(artifactId, kind.number)
          : client.deleteVersion(artifactId, kind.number)
      const actions = {
        restore: () => client.restore(artifactId),
        rotate: () => client.rotateLink(artifactId),
        'clear-password': () => client.clearPassword(artifactId),
        trash: () => client.trash(artifactId),
        purge: () => client.purge(artifactId),
      }
      return actions[kind]()
    },
    onSuccess: (_result, kind) => {
      toast.success(confirmCopy(kind).done)
      setConfirm(null)
      if (kind === 'purge') void navigate({ to: '/artifacts' })
      else refresh()
    },
    onError: (error) => setProblem(error.message || 'That did not work'),
  })

  const rename = useMutation({
    mutationFn: (title: string) => client.rename(artifactId, title),
    onSuccess: () => {
      toast.success('Renamed')
      setPrompt(null)
      refresh()
    },
    onError: (error) => setProblem(`Could not rename the artifact: ${error.message}`),
  })

  const password = useMutation({
    mutationFn: (value: string) => client.setPassword(artifactId, value),
    onSuccess: () => {
      toast.success('Password set')
      setPrompt(null)
      refresh()
    },
    onError: (error) => setProblem(`Could not set the password: ${serverMessage(error)}`),
  })

  const editor = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (pageId?: string) => client.openEditor(artifactId, pageId),
    onSuccess: (copy) => {
      window.location.assign(`/artifacts/edit/${encodeURIComponent(copy.id)}`)
    },
    onError: (error) => toast(`Could not open the editor: ${humanError(error)}`, 'error'),
  })

  const context = page.data?.context
  const editedPage = search.edit ? search.page : undefined
  const pageEntry = useQuery({
    queryKey: [...KEYS.detail(artifactId), 'page-edit', editedPage],
    enabled: Boolean(editedPage),
    retry: false,
    queryFn: () => client.context(artifactId, editedPage),
  })
  const editRequestHandled = useRef(false)
  const openEditor = editor.mutate
  useEffect(() => {
    if (!search.edit) {
      editRequestHandled.current = false
      return
    }
    if (!context) return
    if (editedPage && pageEntry.isPending) return
    if (editRequestHandled.current) return
    editRequestHandled.current = true
    void navigate({ to: '.', search: (prev) => ({ ...prev, edit: undefined }), replace: true })
    const entry = editedPage ? pageEntry.data?.page_edit : context.edit
    if (entry?.state === 'edit' && entry.route === 'sheet')
      window.location.assign(sheetEditorPath(artifactId))
    else if (entry?.state === 'edit' && entry.route === 'agnes' && entry.agnes_url)
      window.location.assign(entry.agnes_url)
    else if (entry?.state === 'edit') openEditor(editedPage)
    else
      toast(
        context.settings_redesign_enabled
          ? 'Editing is not available to you for this artifact.'
          : 'This page cannot be edited from here right now. It may be final, or editing may not be available to you.',
        'warning',
      )
  }, [
    search.edit,
    context,
    navigate,
    openEditor,
    editedPage,
    pageEntry.isPending,
    pageEntry.data,
    artifactId,
  ])

  const openConfirm = (kind: ConfirmKind) => {
    setProblem(undefined)
    setConfirm(kind)
  }

  return {
    query: page,
    loading: 'Loading artifact',
    notFound: `This artifact does not exist, or you cannot open it. ${CUT_LINK_HINT}`,
    failed: (
      <StateView
        state="failed"
        message="Couldn’t load this artifact."
        action={
          <Button variant="secondary" onClick={() => void page.refetch()}>
            Try again
          </Button>
        }
      />
    ),
    sectionsBar: true,
    stickyAside: redesigned,
    notes: ({ artifact, context }) => {
      const viewTabs = context.settings_redesign_enabled ? (
        <UrlTabs
          label="Artifact views"
          source={{ param: 'view' }}
          defaultTab={activeView}
          tabs={[
            { id: 'overview', title: 'Overview', content: null },
            { id: 'connections', title: 'Connections', content: null },
            { id: 'settings', title: 'Settings', content: null },
          ]}
        />
      ) : null
      if (artifact.status === 'trashed') return viewTabs
      const transfer = artifact.ownership_transfer
      const offerBanner = (
        <OfferBanner
          api={api}
          artifactId={artifactId}
          offer={!context.is_owner && transfer?.status === 'pending' ? transfer : null}
        />
      )
      const expires = artifact.expires_at ? Date.parse(artifact.expires_at) : NaN
      const remaining = expires - Date.now()
      const reminder = (artifact.effective_expiry_reminder_days ?? 0) * 86400000
      const needsReview =
        statusOn &&
        context.settings_redesign_enabled &&
        Number.isFinite(expires) &&
        remaining <= reminder
      const items: NoteItem[] = (context.settings_redesign_enabled ? context.reach.checks : [])
        .filter((check) => check.tone !== 'ok')
        .map((check, index) => ({
          id: `artifact-check-${index}`,
          tone: check.tone === 'danger' ? 'danger' : 'warn',
          title: check.text,
          action: atLeast(context.level, 'manage')
            ? { label: 'Review data', href: '#pd-data' }
            : undefined,
        }))
      if (needsReview)
        items.push({
          id: 'artifact-validity',
          tone: 'warn',
          title: (
            <>
              {remaining <= 0
                ? 'Check this artifact before relying on it.'
                : 'This artifact’s validity ends soon.'}{' '}
              Valid until{' '}
              <Timestamp value={validUntilDate(artifact.expires_at)} mode="absolute" dateOnly />.
              Sharing and live data stay unchanged.
            </>
          ),
          action: atLeast(context.level, 'manage')
            ? { label: 'Review publication and validity', href: '#lifecycle' }
            : artifact.url
              ? { label: 'Open artifact', href: artifact.url, external: true }
              : undefined,
        })
      const urgentNotes = items.length ? <Note items={byUrgency(items)} /> : null
      if (!context.knowledge_spaces_enabled || !context.space_reader_enabled)
        return (
          <>
            {offerBanner}
            {urgentNotes}
            {viewTabs}
          </>
        )
      if (contextPending)
        return (
          <>
            {offerBanner}
            {urgentNotes}
            <StateView state="loading" message="Loading space navigation" />
            {viewTabs}
          </>
        )
      return (
        <>
          {offerBanner}
          <SpaceContext
            client={client}
            artifactId={artifactId}
            spaceShareId={activePath.at(-1)}
            spacePath={activePath}
            isSpace={context.is_space}
            canManage={abilities(artifact, context).manage}
            readerUrl={artifact.url}
            notes={items}
          />
          {viewTabs}
        </>
      )
    },
    rememberSections: true,
    sectionMemoryKey: (sectionId) => JINJA_SECTION_KEYS[sectionId] ?? sectionId,
    header: ({ artifact, context }) => {
      const can = abilities(artifact, context)
      const entry = context.edit
      const sourceUrl =
        navigationEnabled && search.version && artifact.url
          ? `${artifact.url}/v/${search.version}`
          : artifact.url
      const openUrl = contextualReaderUrl(sourceUrl)
      const links = shareLinks(artifact)
        .filter((link) => !contextPending || link.label !== 'reader')
        .map((link) => (link.label === 'reader' ? { ...link, url: openUrl ?? link.url } : link))
      const documentEditAction =
        entry?.state === 'edit' && can.manage && !can.trashed ? (
          entry.route === 'agnes' && entry.agnes_url ? (
            <Button asChild variant="secondary">
              <AppLink
                href={entry.agnes_url}
                title={`This page is edited with ${brand}${entry.reason ? ` because ${entry.reason}` : ''}.`}
              >
                Edit with {brand}
              </AppLink>
            </Button>
          ) : (
            <Button
              variant="secondary"
              disabled={editor.isPending}
              onClick={() => editor.mutate(undefined)}
            >
              {editor.isPending ? 'Opening…' : 'Edit'}
            </Button>
          )
        ) : entry?.state === 'final' && can.manage && !context.settings_redesign_enabled ? (
          <Button
            variant="secondary"
            disabledReason="This page is final. Reopen it as a draft to edit it."
          >
            Reopen as draft to edit
          </Button>
        ) : undefined
      const sheetAccess = sheetEditState({
        entry,
        trashed: can.trashed,
        switchedOff: !sheetsEnabled,
      })
      const sheetEditAction = !can.manage ? undefined : sheetAccess.readOnly ? (
        <Button variant="secondary" disabledReason={sheetAccess.reason ?? undefined}>
          Edit sheet
        </Button>
      ) : (
        <Button asChild variant="secondary">
          <AppLink href={sheetEditorPath(artifact.id)}>Edit sheet</AppLink>
        </Button>
      )
      const editAction =
        isSheetArtifact(artifact) || entry?.route === 'sheet' ? sheetEditAction : documentEditAction
      const headerShare = !editAction && context.quick_share_enabled && can.owner && !can.trashed
      const statusFact = artifactStatusFact(artifact.status, artifact.expires_at, statusOn)
      const menu: OverflowMenuItem[] = [
        ...links.map((link) => ({
          label: `Copy ${link.label} link`,
          onSelect: () => void copyArtifactLink(link.url),
        })),
        ...(context.ask_url ? [{ label: `Ask ${brand}`, href: context.ask_url }] : []),
        ...(can.owner && !can.trashed && !headerShare
          ? [
              {
                label: 'Share…',
                onSelect: () =>
                  context.quick_share_enabled ? setShareOpen(true) : openSection('pd-access'),
              },
            ]
          : []),
        ...(context.settings_redesign_enabled && can.manage && !can.trashed
          ? [
              {
                label: 'Settings…',
                onSelect: () => openSection(statusOn ? 'lifecycle' : 'pd-readers'),
              },
            ]
          : []),
        ...(can.rename ? [{ label: 'Rename…', onSelect: () => setPrompt('rename') }] : []),
        ...(can.rotate ? [{ label: 'Rotate link', onSelect: () => openConfirm('rotate') }] : []),
        ...(can.setPassword
          ? [
              {
                label: artifact.has_password ? 'Change password' : 'Set password',
                onSelect: () => setPrompt('password'),
              },
            ]
          : []),
        ...(can.clearPassword
          ? [{ label: 'Clear password', onSelect: () => openConfirm('clear-password') }]
          : []),
        ...(can.trash
          ? [
              {
                label: 'Move to trash',
                danger: true,
                separator: true,
                onSelect: () => openConfirm('trash'),
              },
            ]
          : []),
        ...(can.purge
          ? [
              {
                label: 'Purge permanently',
                danger: true,
                separator: true,
                onSelect: () => openConfirm('purge'),
              },
            ]
          : []),
      ]
      return {
        title: artifact.title ?? 'Untitled',
        kind: 'page',
        back: { href: listHref(search.return), label: 'Artifacts' },
        crumbs: activeAncestors.map((parent, index) => ({
          label: parent.title,
          href: spaceManageHref(parent.id, activePath[index - 1], activePath.slice(0, index)),
        })),
        tags: (artifact.head_keywords ?? []).length ? (
          <>
            {(artifact.head_keywords ?? []).map((keyword) => (
              <TagChip
                key={keyword}
                onSelect={
                  context.tags_link_to_list
                    ? () => void navigate({ href: topicHref(keyword) })
                    : undefined
                }
                selectLabel={`Show artifacts tagged ${keyword}`}
              >
                {keyword}
              </TagChip>
            ))}
          </>
        ) : undefined,
        subtitle: context.settings_redesign_enabled ? (
          artifact.head_summary
        ) : (
          <>
            A self-contained document at a stable link, with numbered versions and comments. Owned
            by <strong>{context.owner_label}</strong> · {metaLine(artifact, context).join(' · ')}
          </>
        ),
        facts: context.settings_redesign_enabled
          ? [
              {
                label: 'Current version',
                value: artifact.head_version
                  ? `Version ${artifact.head_version}`
                  : 'No published version',
              },
              ...(statusFact ? [{ label: 'Status', value: statusFact }] : []),
              ...(versions.data?.data
                .filter(
                  (version) => version.number === artifact.head_version && version.finalized_at,
                )
                .map((version) => ({
                  label: 'Content updated',
                  value: <Timestamp value={version.finalized_at} />,
                })) ?? []),
            ]
          : undefined,
        primaryAction: can.restore ? (
          <Button onClick={() => openConfirm('restore')}>Restore from trash</Button>
        ) : artifact.url && !contextPending ? (
          <Button asChild>
            <AppLink href={openUrl ?? artifact.url} external>
              Open
            </AppLink>
          </Button>
        ) : undefined,
        secondaryAction:
          editAction ??
          (headerShare ? (
            <Button variant="secondary" onClick={() => setShareOpen(true)}>
              Share
            </Button>
          ) : artifact.url && !contextPending ? (
            <Button
              variant="secondary"
              onClick={() => void copyArtifactLink(openUrl ?? artifact.url ?? '')}
            >
              Copy link
            </Button>
          ) : undefined),
        menu,
        menuLabel: `More actions for ${artifact.title ?? 'this artifact'}`,
      }
    },
    aside: ({ artifact, context }) => {
      const systems = headSystemFacts(context)
      if (context.settings_redesign_enabled) {
        const named = [
          ...(context.shared_groups ?? [])
            .filter((group) => !group.is_everyone)
            .map((group) => ({
              id: `group:${group.id}`,
              name: group.name,
              role: roleName(group.level),
              kind: 'Group',
            })),
          ...(context.shared_people ?? []).map((person) => ({
            id: `person:${person.user_id}`,
            name: person.name,
            role: roleName(person.level),
            kind: 'Person',
          })),
        ]
        return [
          {
            id: 'pd-saved-access',
            title: 'Saved access',
            body: (
              <div className="tw:flex tw:flex-col tw:gap-3">
                {inlineSharing ? (
                  <SharingSummary sharing={sharing} />
                ) : (
                  <p className="tw:m-0">{context.reach.who.text}</p>
                )}
                {atLeast(context.level, 'owner') ? (
                  <LongList
                    rows={named}
                    noun={{ one: 'recipient', other: 'recipients' }}
                    matches={(person, query) =>
                      matchesAllTerms([person.name, person.kind, person.role], query)
                    }
                  >
                    {(rows) => (
                      <FactList
                        facts={rows.map((person) => ({ label: person.name, value: person.role }))}
                      />
                    )}
                  </LongList>
                ) : (
                  <p className="tw:m-0 tw:text-muted-foreground">
                    {context.shared_people_count} named people ·{' '}
                    {(context.shared_groups ?? []).filter((group) => !group.is_everyone).length}{' '}
                    groups
                  </p>
                )}
                <p className="tw:m-0 tw:text-muted-foreground">
                  {artifact.comments_open
                    ? 'Anyone who can open it may comment'
                    : 'Commenters and Editors may comment'}{' '}
                  ·{' '}
                  {artifact.comments_visible
                    ? 'comments visible to everyone'
                    : 'own comments only; Editors see all'}
                  {artifact.form_responses ? ' · answers enabled' : ''}
                </p>
                <AppLink
                  href="#pd-access"
                  onClick={(event) => {
                    event.preventDefault()
                    openSection('pd-access')
                  }}
                >
                  {atLeast(context.level, 'owner') ? 'Manage sharing' : 'View sharing'}
                </AppLink>
              </div>
            ),
          },
          {
            id: 'pd-identity',
            title: 'Artifact context',
            body: (
              <FactList
                facts={[
                  { label: 'Owner', value: context.owner_label },
                  { label: 'Your access', value: roleName(context.level) },
                  { label: 'Live data', value: context.reach.data.text },
                  ...systems,
                  ...(statusOn
                    ? [
                        {
                          label: 'Content valid until',
                          value: artifact.expires_at ? (
                            <Timestamp
                              value={validUntilDate(artifact.expires_at)}
                              mode="absolute"
                              dateOnly
                            />
                          ) : (
                            'No end date'
                          ),
                        },
                      ]
                    : []),
                  {
                    label: 'Created',
                    value: (
                      <Timestamp value={artifact.effective_created_at ?? artifact.created_at} />
                    ),
                  },
                  {
                    label: 'Updated',
                    value: (
                      <Timestamp value={artifact.effective_updated_at ?? artifact.updated_at} />
                    ),
                  },
                ]}
              />
            ),
          },
          {
            id: 'pd-attention',
            title: 'Work & attention',
            body: (
              <div>
                <ListRow
                  title={`${context.threads_open} open comments`}
                  href="#pd-comments-section"
                  onClick={(event) => {
                    event.preventDefault()
                    openSection('pd-comments-section')
                  }}
                />
                <ListRow
                  title={
                    versions.data
                      ? pluralize(versions.data.data.length, 'version')
                      : 'Version history'
                  }
                  sub={
                    artifact.head_version ? `Current version v${artifact.head_version}` : undefined
                  }
                  href="#pd-versions"
                  onClick={(event) => {
                    event.preventDefault()
                    openSection('pd-versions')
                  }}
                />
                <ListRow
                  title={
                    decisions.data ? pluralize(decisions.data.data.length, 'decision') : 'Decisions'
                  }
                  href="#pd-decisions"
                  onClick={(event) => {
                    event.preventDefault()
                    openSection('pd-decisions')
                  }}
                />
                <ListRow
                  title="Connections & Pages"
                  href="#pd-connections-section"
                  onClick={(event) => {
                    event.preventDefault()
                    openSection('pd-connections-section')
                  }}
                />
                {(requests.data ?? []).length > 0 && owner && (
                  <ListRow
                    title="Access requests need a decision"
                    href="#access-requests"
                    onClick={(event) => {
                      event.preventDefault()
                      openSection('access-requests')
                    }}
                  />
                )}
              </div>
            ),
          },
          {
            id: 'pd-personal',
            title: 'For you',
            body: (
              <Collapsible open={personalOpen} onOpenChange={setPersonalOpen}>
                <Collapsible.Trigger asChild>
                  <Button variant="inline">My labels & watching</Button>
                </Collapsible.Trigger>
                <Collapsible.Content forceMount hidden={!personalOpen}>
                  <div className="tw:flex tw:flex-col tw:gap-6">
                    <div id="pd-tags">
                      <LabelsSection
                        client={client}
                        artifactId={artifactId}
                        labels={context.my_tags}
                        trashed={artifact.status === 'trashed'}
                        onSaved={refresh}
                      />
                    </div>
                    {artifact.status !== 'trashed' && (
                      <div id="pd-watch">
                        <div id={!manager ? 'pd-notifications' : undefined}>
                          <WatchSection
                            client={client}
                            apiClient={api}
                            artifact={{ id: artifactId, title: artifact.title ?? '' }}
                            agentProfiles={agentProfiles}
                            statusEvents={statusOn}
                          />
                        </div>
                      </div>
                    )}
                  </div>
                </Collapsible.Content>
              </Collapsible>
            ),
          },
        ]
      }
      return [
        {
          id: 'pd-reach',
          title: 'Who sees what',
          body: (
            <div className="tw:flex tw:flex-col tw:gap-6">
              {inlineSharing && <SharingSummary sharing={sharing} />}
              <ReachCard
                reach={context.reach}
                isPageAdmin={context.is_page_admin}
                canShare={atLeast(context.level, 'owner') && artifact.status !== 'trashed'}
                hideAudience={inlineSharing}
                canChangeData={
                  atLeast(context.level, 'manage') &&
                  artifact.status !== 'trashed' &&
                  Boolean(context.data_panel)
                }
              />
            </div>
          ),
        },
        ...(systems.length > 0
          ? [
              {
                id: 'pd-systems',
                title: 'Systems',
                body: <FactList facts={systems} layout="columns" />,
              },
            ]
          : []),
      ]
    },
    sections: ({ artifact, context }) => {
      const can = abilities(artifact, context)
      const head = artifact.head_version
      const liveVersions = (versions.data?.data ?? [])
        .filter((v) => v.state === 'live')
        .map((v) => v.number)
        .sort((a, b) => b - a)
      const sections: DetailSection[] = [
        ...(context.knowledge_spaces_enabled && !can.trashed
          ? [
              {
                id: 'pd-space',
                title: 'Spaces',
                meta: spacesMeta,
                collapsible:
                  context.settings_redesign_enabled && !context.is_space
                    ? ('closed' as const)
                    : ('open' as const),
                body: contextPending ? (
                  <StateView state="loading" message="Loading space navigation" />
                ) : (
                  <SpaceSection
                    client={client}
                    artifactId={artifactId}
                    spaceTitle={artifact.title || 'this space'}
                    enabled={context.is_space}
                    spaceShareId={artifact.share_id}
                    ancestorPath={activePath}
                    readerEnabled={context.space_reader_enabled}
                    readerUrl={artifact.url}
                    canEdit={can.manage}
                  />
                ),
              },
              {
                id: 'pd-pages',
                title: 'Pages',
                collapsible:
                  context.has_pages || search.page ? ('open' as const) : ('closed' as const),
                body: contextPending ? (
                  <StateView state="loading" message="Loading space navigation" />
                ) : (
                  <PagesSection
                    client={client}
                    artifactId={artifactId}
                    canEdit={
                      !isSheetArtifact(artifact) &&
                      can.manage &&
                      (context.settings_redesign_enabled || artifact.status !== 'final')
                    }
                    pageId={search.page}
                    pageVersion={search.page_version}
                    readerEnabled={context.space_reader_enabled}
                    treeEnabled={context.confluence_import_enabled}
                    readerUrl={artifact.url}
                    spacePath={activePath}
                    viewHints={viewHints}
                    onSelectPage={(pageId) => {
                      void navigate({
                        to: '.',
                        search: (prev) => ({ ...prev, page: pageId, page_version: undefined }),
                        hash: 'pd-pages',
                      })
                    }}
                  />
                ),
              },
            ]
          : []),
        {
          id: 'pd-access',
          title: inlineSharing ? 'Sharing' : 'People & access',
          meta: inlineSharing ? undefined : accessMeta(artifact, context),
          collapsible: 'open' as const,
          body: (
            <AccessBody
              inlineSharing={Boolean(inlineSharing)}
              editor={
                <SharingEditor
                  api={api}
                  sharing={sharing}
                  ownerLabel={context.owner_label}
                  brand={instanceName}
                  summaryInEditor
                />
              }
              classic={
                <AccessSection
                  api={api}
                  client={client}
                  artifact={artifact}
                  groups={context.shared_groups ?? []}
                  people={context.shared_people ?? []}
                  peopleCount={context.shared_people_count}
                  ownerLabel={context.owner_label}
                  isOwner={context.is_owner}
                  brand={instanceName}
                  publicLinks={context.public_links}
                  canShare={can.owner && !can.trashed}
                  canEditRules={can.manage && !can.trashed && !redesigned}
                  onShare={context.quick_share_enabled ? () => setShareOpen(true) : undefined}
                />
              }
              guests={
                context.guests_enabled && can.manage ? (
                  <GuestsSection client={client} artifactId={artifactId} />
                ) : null
              }
              transfer={
                <OwnerTransferControl
                  api={api}
                  artifactId={artifactId}
                  ownerId={artifact.owner_user_id}
                  offer={context.is_owner ? artifact.ownership_transfer : null}
                  canOffer={context.is_owner && !can.trashed}
                />
              }
            />
          ),
        },
        {
          id: 'pd-tags',
          title: 'My labels',
          meta: context.my_tags ? pluralize(context.my_tags.length, 'label') : 'not available',
          collapsible: 'open',
          body: (
            <LabelsSection
              client={client}
              artifactId={artifactId}
              labels={context.my_tags}
              trashed={can.trashed}
              onSaved={refresh}
            />
          ),
        },
        ...(artifact.head_summary ||
        (artifact.head_keywords ?? []).length > 0 ||
        context.can_edit_summary
          ? [
              {
                id: 'pd-summary',
                title: context.settings_redesign_enabled ? 'Summary & tags' : 'Summary and tags',
                meta: artifact.head_summary ? `v${head}` : 'not written yet',
                collapsible: 'open' as const,
                body: (
                  <SummarySection
                    client={client}
                    artifact={artifact}
                    context={context}
                    onSaved={refresh}
                    onNavigate={(href) => void navigate({ href })}
                  />
                ),
              },
            ]
          : []),
        {
          id: 'pd-versions',
          title: context.settings_redesign_enabled ? 'Versions' : 'Version history',
          meta: versions.data
            ? `${versions.data.data.length}${head ? ` · current version v${head}` : ''}`
            : undefined,
          collapsible: 'open',
          description:
            context.settings_redesign_enabled && can.manage && can.trashed
              ? 'Restore this artifact before changing its versions.'
              : undefined,
          body: (
            <VersionsSection
              versions={versions.data?.data}
              loading={versions.isPending}
              failed={versions.isError ? versions : null}
              head={head}
              readers={versions.data?.reader_version}
              canManage={can.manage && (!context.settings_redesign_enabled || !can.trashed)}
              onCompare={(number) =>
                head && setCompare([Math.min(number, head), Math.max(number, head)])
              }
              onMakeCurrent={(number) => openConfirm({ kind: 'make-current', number })}
              onDelete={(number) => openConfirm({ kind: 'delete-version', number })}
            />
          ),
        },
        ...(decisions.data &&
        (decisions.data.data.length > 0 || (decisions.data.may_manage && !can.trashed))
          ? [
              {
                id: 'pd-decisions',
                title: 'Decisions',
                meta:
                  decisions.data.data.length > 0
                    ? `${decisions.data.data.length} recorded`
                    : 'none yet',
                collapsible: 'open' as const,
                body: (
                  <DecisionsSection
                    client={client}
                    artifactId={artifactId}
                    data={decisions.data}
                    canWrite={decisions.data.may_manage && !can.trashed}
                    aiAvailable={context.summary_ai_available}
                    head={head}
                    liveVersions={liveVersions}
                    focus={decisionFocus}
                    onChanged={refresh}
                  />
                ),
              },
            ]
          : []),
        {
          id: 'pd-comments-section',
          title: 'Comments',
          meta: `${context.threads_open} open`,
          collapsible: 'open',
          body: (
            <CommentsSection
              client={client}
              artifactId={artifactId}
              canModerate={can.manage}
              trashed={can.trashed}
              head={head}
              foldUrl={context.fold_url}
              commentsVisible={Boolean(artifact.comments_visible)}
              reviewUrl={artifact.review_url}
              liveVersions={liveVersions}
              importedFirst={Boolean(context.imported_first)}
              imagesEnabled={Boolean(context.knowledge_spaces_enabled)}
              onChanged={refresh}
            />
          ),
        },
        ...(redesigned && can.manage && !can.trashed
          ? [
              {
                id: 'pd-comment-settings',
                title: 'Collaboration permissions',
                meta: rulesSummary(rulesOf(artifact)),
                collapsible: 'closed' as const,
                body: (
                  <CommentRules
                    key={artifact.id}
                    client={client}
                    artifact={artifact}
                    onDirtyChange={setCommentRulesDirty}
                    showCancel
                  />
                ),
              },
            ]
          : []),
        {
          id: 'pd-connections-section',
          title: 'Knowledge map',
          meta: 'related artifacts, references and decisions',
          collapsible: 'open',
          body: (
            <KnowledgeSection
              client={client}
              artifactId={artifactId}
              canEdit={can.manage && !can.trashed}
              onShowDecision={showDecision}
            />
          ),
        },
        ...(nearbyShown && !can.trashed
          ? [
              {
                id: NEARBY_SECTION,
                title: 'Nearby artifacts',
                meta: 'other artifacts that cover a similar topic',
                collapsible: 'closed' as const,
                open: nearbyOpen,
                onOpenChange: (open: boolean) =>
                  setSectionOpen((current) => ({ ...current, [NEARBY_SECTION]: open })),
                body: (
                  <NearbySection
                    client={client}
                    artifactId={artifactId}
                    query={nearby}
                    active={nearbyOpen}
                    canEdit={can.manage && !can.trashed}
                    pageLinks={context.space_reader_enabled === true}
                  />
                ),
              },
            ]
          : []),
        ...(artifact.url
          ? [
              {
                id: 'pd-links',
                title: 'Links to share',
                meta: 'where this artifact can be opened: reader, review, presentation, raw',
                collapsible: 'closed' as const,
                body: <ShareLinks links={shareLinks(artifact)} />,
              },
            ]
          : []),
        ...(can.manage && !can.trashed ? settings.sections(artifact, context, brand) : []),
        ...(can.manage && !can.trashed && context.data_panel
          ? [
              {
                id: 'pd-data',
                title: 'Data',
                meta: dataMeta(dataModeOf(context.data_panel), dataReview.data, dataManifest.data),
                collapsible:
                  dataModeOf(context.data_panel) === 'none'
                    ? ('closed' as const)
                    : ('open' as const),
                body: (
                  <DataSection
                    client={client}
                    artifactId={artifactId}
                    panel={context.data_panel}
                    pageAdmin={context.is_page_admin}
                    redesigned={redesigned}
                    onDirtyChange={setDataDirty}
                  />
                ),
              },
            ]
          : []),
        ...(can.owner && !can.trashed && (requests.data ?? []).length > 0
          ? [
              {
                id: 'access-requests',
                title: 'Access requests',
                meta: pluralize((requests.data ?? []).length, 'pending request'),
                collapsible: 'open' as const,
                body: (
                  <AccessRequestsSection
                    client={client}
                    artifactId={artifactId}
                    requests={requests.data ?? []}
                    quickShare={context.quick_share_enabled}
                  />
                ),
              },
            ]
          : []),
        ...(can.manage
          ? [
              {
                id: 'pd-analytics',
                title: context.settings_redesign_enabled ? 'Analytics' : 'Access analytics',
                meta: [
                  artifact.readership_enabled ? 'recording on' : 'recording off',
                  ...(reads.data ? [pluralize(reads.data.summary.total, 'open')] : []),
                ].join(' · '),
                collapsible: artifact.readership_enabled ? ('open' as const) : ('closed' as const),
                body: (
                  <AnalyticsSection
                    client={client}
                    artifactId={artifactId}
                    recording={Boolean(artifact.readership_enabled)}
                    visibility={artifact.visibility}
                    publicUrl={artifact.url}
                  />
                ),
              },
            ]
          : []),
        ...(can.manage && (context.is_owner || !context.is_page_admin)
          ? [
              {
                id: 'pd-notifications',
                title: 'Webhooks',
                meta: subscriptionsMeta(webhooks.data, watches.data),
                collapsible: 'closed' as const,
                body: (
                  <WebhooksSection
                    client={client}
                    apiClient={api}
                    finalEventsEnabled={Boolean(context.settings_redesign_enabled)}
                    statusEventsEnabled={statusOn}
                    artifact={{ id: artifactId, title: artifact.title ?? '' }}
                    agentProfiles={agentProfiles}
                    trashed={can.trashed}
                  />
                ),
              },
            ]
          : can.trashed
            ? []
            : [
                {
                  id: 'pd-notifications',
                  title: 'Watch this artifact',
                  meta: watchMeta(watches.data),
                  collapsible: 'closed' as const,
                  body: (
                    <WatchSection
                      client={client}
                      apiClient={api}
                      artifact={{ id: artifactId, title: artifact.title ?? '' }}
                      agentProfiles={agentProfiles}
                      canManage={can.manage}
                      statusEvents={statusOn}
                    />
                  ),
                },
              ]),
        ...(context.is_page_admin
          ? [
              {
                id: 'pd-transfer',
                title: 'Transfer ownership (Admin)',
                meta: 'admin only',
                collapsible: 'closed' as const,
                body: (
                  <TransferSection
                    client={client}
                    artifactId={artifactId}
                    dataMode={context.data_panel ? dataModeOf(context.data_panel) : null}
                  />
                ),
              },
            ]
          : []),
      ]
      if (!context.settings_redesign_enabled) return sections
      const select = (...ids: string[]) =>
        ids.flatMap((id) => sections.filter((section) => section.id === id))
      const rulesChanged =
        select('pd-comment-settings').length > 0 ? changedRules(rulesOf(artifact)) : []
      const sharingSection = select('pd-access').map((section) => ({
        ...section,
        title: 'Sharing',
        meta: [inlineSharing ? sharing.savedSummary : context.reach.who.text, ...rulesChanged]
          .filter(Boolean)
          .join(' · '),
        body: (
          <div className="tw:flex tw:flex-col tw:gap-6">
            {section.body}
            {select('pd-comment-settings', 'access-requests').map((part) => (
              <div key={part.id} id={part.id}>
                {part.body}
              </div>
            ))}
          </div>
        ),
      }))
      const maintenance: DetailSection[] =
        can.rename || can.rotate || can.trash || can.restore || can.purge
          ? [
              {
                id: 'pd-maintenance',
                title: 'Ownership & maintenance',
                meta: 'Name, link and ownership',
                body: (
                  <div className="tw:flex tw:flex-col tw:gap-4">
                    <FactList facts={[{ label: 'Owner', value: context.owner_label }]} />
                    <div className="tw:flex tw:flex-wrap tw:gap-2">
                      {can.rename && (
                        <Button variant="secondary" onClick={() => setPrompt('rename')}>
                          Rename artifact
                        </Button>
                      )}
                      {can.rotate && (
                        <Button variant="secondary" onClick={() => openConfirm('rotate')}>
                          Rotate link
                        </Button>
                      )}
                      {can.trash && (
                        <Button variant="danger" onClick={() => openConfirm('trash')}>
                          Move to trash
                        </Button>
                      )}
                      {can.restore && (
                        <Button onClick={() => openConfirm('restore')}>Restore artifact</Button>
                      )}
                      {can.purge && (
                        <Button variant="danger" onClick={() => openConfirm('purge')}>
                          Purge permanently
                        </Button>
                      )}
                    </div>
                    {select('pd-transfer').map((part) => (
                      <div key={part.id} id={part.id}>
                        {part.body}
                      </div>
                    ))}
                  </div>
                ),
              },
            ]
          : select('pd-transfer')
      const byView: Record<NonNullable<ArtifactDetailSearch['view']>, DetailSection[]> = {
        overview: select(
          'pd-summary',
          'pd-comments-section',
          'pd-versions',
          'pd-decisions',
          'pd-analytics',
        ),
        connections: select('pd-connections-section', NEARBY_SECTION, 'pd-pages', 'pd-space'),
        settings: [
          ...sharingSection,
          ...select('pd-readers').map((section) => ({ ...section, title: 'Reader experience' })),
          ...select('lifecycle'),
          {
            id: 'pd-data',
            title: 'Data',
            meta: context.reach.data.text,
            body: (
              <div className="tw:flex tw:flex-col tw:gap-4">
                <ReachCard
                  reach={context.reach}
                  isPageAdmin={context.is_page_admin}
                  canShare={false}
                  canChangeData={false}
                  hideAudience
                />
                {select('pd-data')[0]?.body}
              </div>
            ),
          },
          ...select('pd-chat'),
          ...select('pd-notifications')
            .filter((section) => section.title === 'Webhooks')
            .map((section) => ({ ...section, title: 'Automations' })),
          ...select('pd-links'),
          ...maintenance,
        ],
      }
      if (can.trashed) return maintenance
      return Object.entries(byView).flatMap(([view, members]) =>
        members.map((section) => ({
          ...section,
          hidden: view !== activeView,
          collapsible: 'closed' as const,
          open:
            section.open ??
            retainedSectionOpen(sectionOpen, section.id, window.location.hash.slice(1)),
          onOpenChange: (open: boolean) =>
            setSectionOpen((current) => ({ ...current, [section.id]: open })),
        })),
      )
    },
    children: page.data ? (
      <>
        {redesigned ? (
          <LeaveGuard
            dirty={
              settings.dirty || sharing.dirty || sharing.busy || commentRulesDirty || dataDirty
            }
            tabParam="view"
          />
        ) : (
          settings.guard
        )}
        {settings.markFinalDialog}
        {confirm && (
          <ConfirmAction
            open
            {...confirmCopy(confirm)}
            busy={run.isPending}
            error={problem}
            onCancel={() => setConfirm(null)}
            onConfirm={() => run.mutate(confirm)}
          />
        )}
        {prompt === 'rename' && (
          <TextPromptDialog
            open
            title="Rename artifact"
            label="Title"
            initial={page.data.artifact.title ?? ''}
            confirmLabel="Rename"
            busy={rename.isPending}
            error={problem}
            onCancel={() => setPrompt(null)}
            onConfirm={(title) => rename.mutate(title)}
          />
        )}
        {prompt === 'password' && (
          <TextPromptDialog
            open
            secret
            title="Set a password"
            body={`Readers must enter this to open the link. Use at least ${MIN_LINK_PASSWORD_LENGTH} characters.`}
            label="Password"
            confirmLabel="Save"
            busy={password.isPending}
            error={problem}
            onCancel={() => setPrompt(null)}
            onConfirm={(value) => password.mutate(value)}
          />
        )}
        {page.data.context.quick_share_enabled && (
          <ArtifactShareDialog
            open={shareOpen}
            api={api}
            client={client}
            artifact={page.data.artifact}
            context={page.data.context}
            brand={instanceName}
            requests={requests.data ?? []}
            guests={
              Boolean(page.data.context.guests_enabled) &&
              abilities(page.data.artifact, page.data.context).manage
            }
            onClose={() => setShareOpen(false)}
            onMoreOptions={() => openSection('pd-access')}
          />
        )}
        {compare && versions.data && (
          <CompareDialog
            client={client}
            artifactId={artifactId}
            readerUrl={page.data.artifact.url}
            versions={versions.data.data}
            initial={compare}
            onClose={() => setCompare(null)}
          />
        )}
      </>
    ) : null,
  }
}

type HeadSystem = NonNullable<PageContext['head_content_system']>

function headSystemValue(system: HeadSystem) {
  return system.href ? <AppLink href={system.href}>{system.label}</AppLink> : system.label
}

function headSystemFacts(context: PageContext): Fact[] {
  const facts: Fact[] = []
  if (context.head_content_system)
    facts.push({ label: 'Content system', value: headSystemValue(context.head_content_system) })
  if (context.head_design_system)
    facts.push({ label: 'Design system', value: headSystemValue(context.head_design_system) })
  return facts
}
