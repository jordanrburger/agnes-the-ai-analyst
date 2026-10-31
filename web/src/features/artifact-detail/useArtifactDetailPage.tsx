import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouterState } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  ConfirmAction,
  FactList,
  type Fact,
  StateView,
  type DetailPageProps,
  type OverflowMenuItem,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { abilities, confirmCopy, type ConfirmKind } from './actions'
import { artifactDetailApi, KEYS, type ArtifactDetail, type PageContext } from './api'
import { AccessRequestsSection } from './AccessRequestsSection'
import { AccessSection } from './AccessSection'
import { AnalyticsSection } from './AnalyticsSection'
import { CommentsSection } from './CommentsSection'
import { CommentRules } from './CommentRules'
import { CompareDialog } from './CompareDialog'
import { DataSection } from './DataSection'
import { dataMeta, isDataMode } from './data'
import { DecisionsSection } from './DecisionsSection'
import { PagesSection } from './PagesSection'
import { CollectionSection } from './CollectionSection'
import { KnowledgeSection } from './KnowledgeSection'
import { LabelsSection } from './LabelsSection'
import { atLeast, listHref, metaLine, plural, reachLabel, shareLinks } from './model'
import { ReachCard } from './ReachCard'
import { SharingEditor } from './SharingEditor'
import { SharingSummary } from './SharingSummary'
import { useArtifactSharing } from './useArtifactSharing'
import { ShareLinks } from './ShareLinks'
import { SettingsPanel } from './SettingsPanel'
import { settingsSectionForHash } from './settings'
import { useSettingsSections } from './useSettingsSections'
import { SummarySection } from './SummarySection'
import { TextPromptDialog } from './TextPromptDialog'
import { TransferSection } from './TransferSection'
import { VersionsSection } from './VersionsSection'
import { WatchSection } from './WatchSection'
import { WebhooksSection } from './WebhooksSection'

export interface ArtifactPage {
  artifact: ArtifactDetail
  context: PageContext
}

export interface ArtifactDetailSearch {
  return?: string
  edit?: boolean
  page?: string
}

type Prompt = 'rename' | 'password' | null

const copy = (text: string) =>
  navigator.clipboard.writeText(text).then(
    () => toast.success('Link copied'),
    () => toast('Could not copy — select and copy manually', 'error'),
  )

const dataModeOf = (panel: { settings?: { data_mode: string } | null }) => {
  const mode = panel.settings?.data_mode
  return isDataMode(mode) ? mode : 'none'
}

const subscriptionsMeta = (hooks: readonly unknown[] = [], watching: readonly unknown[] = []) =>
  hooks.length + watching.length > 0 ? plural(hooks.length + watching.length, 'webhook') : undefined

const DECISIONS_ANCHOR = 'pd-decisions'

const sharingViewport = () => window.matchMedia?.('(max-width: 980px)')
const subscribeSharingViewport = (changed: () => void) => {
  const media = sharingViewport()
  media?.addEventListener('change', changed)
  return () => media?.removeEventListener('change', changed)
}

export function useArtifactDetailPage(
  api: ApiClient,
  artifactId: string,
  search: ArtifactDetailSearch,
  brand: string,
  instanceName: string,
): DetailPageProps<ArtifactPage> {
  const client = useMemo(() => artifactDetailApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const locationHash = useRouterState({ select: (state) => state.location.hash })
  const page = useQuery({
    queryKey: KEYS.detail(artifactId),
    queryFn: async (): Promise<ArtifactPage> => {
      const [artifact, context] = await Promise.all([
        client.detail(artifactId),
        client.context(artifactId),
      ])
      return { artifact, context }
    },
  })
  const pageTitle = page.data?.artifact.title
  useEffect(() => {
    if (pageTitle) document.title = `${pageTitle} — Artifacts — ${instanceName}`
  }, [pageTitle, instanceName])
  const versions = useQuery({
    queryKey: KEYS.versions(artifactId),
    queryFn: () => client.versions(artifactId),
  })
  const decisions = useQuery({
    queryKey: KEYS.decisions(artifactId),
    queryFn: () => client.decisions(artifactId),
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
  const sharingNarrow = useSyncExternalStore(
    subscribeSharingViewport,
    () => sharingViewport()?.matches ?? false,
    () => false,
  )
  const inlineSharing = redesigned && owner && page.data?.artifact.status !== 'trashed'
  const sharing = useArtifactSharing({
    client,
    brand: instanceName,
    artifact: page.data?.artifact,
    context: page.data?.context,
    enabled: inlineSharing,
  })
  const settings = useSettingsSections(client, artifactId, redesigned)
  const [settingsSection, setSettingsSection] = useState<string | null>(null)
  const [settingsNavigation, setSettingsNavigation] = useState<{
    section: string | null
    after?: () => void
  } | null>(null)
  const [confirm, setConfirm] = useState<ConfirmKind | null>(null)
  const [prompt, setPrompt] = useState<Prompt>(null)
  const [compare, setCompare] = useState<[number, number] | null>(null)
  const [problem, setProblem] = useState<string | undefined>()
  const [commentRulesDirty, setCommentRulesDirty] = useState(false)
  const [decisionFocus, setDecisionFocus] = useState<{ id: string; at: number } | null>(null)

  const changeSettings = (section: string | null, after?: () => void) => {
    if (section === settingsSection && !after) return
    if (settings.dirty) setSettingsNavigation({ section, after })
    else {
      setSettingsSection(section)
      after?.()
    }
  }
  const settingsNavigationRef = useRef(changeSettings)
  settingsNavigationRef.current = changeSettings
  const settingsAvailable = redesigned && manager && page.data?.artifact.status !== 'trashed'
  const shareAvailable = redesigned && owner && page.data?.artifact.status !== 'trashed'
  const chatAvailable = Boolean(page.data?.context.chat_switch)
  useEffect(() => {
    if (!redesigned) return
    const openAnchor = () => {
      const section = settingsSectionForHash(window.location.hash, chatAvailable)
      if (settingsAvailable && section) settingsNavigationRef.current(section)
      else if (shareAvailable && window.location.hash === '#pd-access')
        settingsNavigationRef.current(null)
      else settingsNavigationRef.current(null)
    }
    openAnchor()
    window.addEventListener('hashchange', openAnchor)
    return () => window.removeEventListener('hashchange', openAnchor)
  }, [redesigned, settingsAvailable, shareAvailable, chatAvailable, locationHash])

  const showDecision = (id: string) => {
    if (window.location.hash === `#${DECISIONS_ANCHOR}`)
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
    try {
      await navigator.clipboard.writeText(url)
      toast.success(
        `Link copied. Current access: ${sharing.savedSummary}.${sharing.dirty ? ' Your sharing changes are not saved.' : ''}`,
      )
    } catch {
      toast('Could not copy — select and copy manually', 'error')
    }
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
    onError: (error) => setProblem(`Could not set the password: ${error.message}`),
  })

  const editor = useMutation({
    mutationFn: () => client.openEditor(artifactId),
    onSuccess: (copy) => {
      window.location.assign(`/artifacts/edit/${encodeURIComponent(copy.id)}`)
    },
    onError: (error) => toast(`Could not open the editor: ${error.message}`, 'error'),
  })

  const lifecycle = useMutation({
    mutationFn: (status: 'draft' | 'final') => client.updateSettings(artifactId, { status }),
    onSuccess: (_result, status) => {
      toast.success(status === 'final' ? 'Marked as Final' : 'Marked as Draft')
      refresh()
    },
    onError: (error) => toast(`Could not change status: ${error.message}. Try again.`, 'error'),
  })

  const context = page.data?.context
  useEffect(() => {
    if (!search.edit || !context) return
    void navigate({ to: '.', search: (prev) => ({ ...prev, edit: undefined }), replace: true })
    const entry = context.edit
    if (entry?.state === 'edit' && entry.route === 'agnes' && entry.agnes_url)
      window.location.assign(entry.agnes_url)
    else if (entry?.state === 'edit') editor.mutate()
    else
      toast(
        context.settings_redesign_enabled
          ? 'Editing is not available to you for this artifact.'
          : 'This page cannot be edited from here right now. It may be final, or editing may not be available to you.',
        'warning',
      )
  }, [search.edit, context, navigate, editor])

  const openConfirm = (kind: ConfirmKind) => {
    setProblem(undefined)
    setConfirm(kind)
  }

  return {
    query: page,
    loading: 'Loading artifact',
    notFound: 'This artifact does not exist, or you cannot open it.',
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
    header: ({ artifact, context }) => {
      const can = abilities(artifact, context)
      const entry = context.edit
      const links = shareLinks(artifact)
      const editAction =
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
            <Button variant="secondary" disabled={editor.isPending} onClick={() => editor.mutate()}>
              {editor.isPending ? 'Opening…' : 'Edit'}
            </Button>
          )
        ) : entry?.state === 'final' && can.manage && !context.settings_redesign_enabled ? (
          <Button variant="secondary" disabled>
            Reopen as draft to edit
          </Button>
        ) : undefined
      const menu: OverflowMenuItem[] = [
        ...links.map((link) => ({
          label: `Copy ${link.label} link`,
          onSelect: () => void copyArtifactLink(link.url),
        })),
        ...(context.ask_url ? [{ label: `Ask ${brand}`, href: context.ask_url }] : []),
        ...(can.owner && !can.trashed ? [{ label: 'Share…', href: '#pd-access' }] : []),
        ...(context.settings_redesign_enabled && can.manage && !can.trashed
          ? [{ label: 'Settings…', onSelect: () => changeSettings('lifecycle') }]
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
        subtitle: (
          <>
            A self-contained document at a stable link, with numbered versions and comments. Owned
            by <strong>{context.owner_label}</strong> · {metaLine(artifact, context).join(' · ')}
          </>
        ),
        primaryAction: can.restore ? (
          <Button onClick={() => openConfirm('restore')}>Restore from trash</Button>
        ) : artifact.url ? (
          <Button asChild>
            <AppLink href={artifact.url} target="_blank" rel="noopener">
              Open ↗
            </AppLink>
          </Button>
        ) : undefined,
        secondaryAction:
          editAction ??
          (artifact.url ? (
            <Button variant="secondary" onClick={() => void copyArtifactLink(artifact.url ?? '')}>
              Copy link
            </Button>
          ) : undefined),
        menu,
        menuLabel: `More actions for ${artifact.title ?? 'this artifact'}`,
      }
    },
    aside: ({ artifact, context }) => {
      const systems = headSystemFacts(context)
      return [
        ...(context.settings_redesign_enabled &&
        atLeast(context.level, 'manage') &&
        artifact.status !== 'trashed'
          ? [
              {
                id: 'pd-settings',
                title: 'Settings',
                body: (
                  <FactList
                    facts={settings.sections(artifact, context, brand).map((section) => ({
                      label: section.title,
                      value: (
                        <Button variant="inline" onClick={() => changeSettings(section.id)}>
                          {section.meta}
                        </Button>
                      ),
                    }))}
                  />
                ),
              },
            ]
          : []),
        {
          id: 'pd-reach',
          title: 'Who sees what',
          body: (
            <div className="tw:flex tw:flex-col tw:gap-6">
              {inlineSharing && !sharingNarrow && <SharingSummary sharing={sharing} />}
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
      return [
        ...(context.knowledge_spaces_enabled && !can.trashed
          ? [
              {
                id: 'pd-pages',
                title: 'Pages',
                collapsible:
                  context.settings_redesign_enabled && !context.has_pages
                    ? ('closed' as const)
                    : ('open' as const),
                body: (
                  <PagesSection
                    client={client}
                    artifactId={artifactId}
                    canEdit={
                      can.manage &&
                      (context.settings_redesign_enabled || artifact.status !== 'final')
                    }
                    pageId={search.page}
                    onSelectPage={(pageId) => {
                      void navigate({
                        to: '.',
                        search: (prev) => ({ ...prev, page: pageId }),
                        hash: 'pd-pages',
                      })
                    }}
                  />
                ),
              },
              {
                id: 'pd-collection',
                title: 'Artifact Collections',
                collapsible:
                  context.settings_redesign_enabled && !context.is_collection
                    ? ('closed' as const)
                    : ('open' as const),
                body: (
                  <CollectionSection
                    client={client}
                    artifactId={artifactId}
                    enabled={context.is_collection}
                    readerEnabled={context.collection_reader_enabled}
                    readerUrl={artifact.url}
                    canEdit={can.manage}
                  />
                ),
              },
            ]
          : []),
        {
          id: 'pd-access',
          title: inlineSharing ? 'Sharing' : 'People & access',
          meta: inlineSharing
            ? undefined
            : [
                reachLabel(artifact, context.public_links),
                plural((context.shared_groups ?? []).length, 'group'),
              ].join(' · '),
          collapsible: inlineSharing ? undefined : ('open' as const),
          body: inlineSharing ? (
            <SharingEditor
              sharing={sharing}
              ownerLabel={context.owner_label}
              brand={instanceName}
              summaryInEditor={sharingNarrow}
            />
          ) : (
            <AccessSection
              api={api}
              showPeopleSummary={Boolean(context.settings_redesign_enabled)}
              client={client}
              artifact={artifact}
              groups={context.shared_groups ?? []}
              ownerLabel={context.owner_label}
              brand={instanceName}
              publicLinks={context.public_links}
              canShare={can.owner && !can.trashed}
              canEditRules={can.manage && !can.trashed}
            />
          ),
        },
        {
          id: 'pd-tags',
          title: 'My labels',
          meta: context.my_tags ? plural(context.my_tags.length, 'label') : 'not available',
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
                title: 'Summary and tags',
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
          title: 'Version history',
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
              failed={versions.isError ? versions.error.message : null}
              head={head}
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
              onChanged={refresh}
            />
          ),
        },
        ...(inlineSharing
          ? [
              {
                id: 'pd-comment-settings',
                title: 'Comment settings',
                collapsible: 'closed' as const,
                body: (
                  <CommentRules
                    key={artifact.id}
                    client={client}
                    artifact={artifact}
                    onDirtyChange={setCommentRulesDirty}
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
        ...(can.manage && !can.trashed && !context.settings_redesign_enabled
          ? settings.sections(artifact, context, brand)
          : []),
        ...(can.manage && !can.trashed && context.data_panel
          ? [
              {
                id: 'pd-data',
                title: 'Data',
                meta: dataMeta(dataModeOf(context.data_panel), undefined),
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
                meta: plural((requests.data ?? []).length, 'pending request'),
                collapsible: 'open' as const,
                body: (
                  <AccessRequestsSection
                    client={client}
                    artifactId={artifactId}
                    requests={requests.data ?? []}
                  />
                ),
              },
            ]
          : []),
        ...(can.manage
          ? [
              {
                id: 'pd-analytics',
                title: 'Access analytics',
                meta: [
                  artifact.readership_enabled ? 'recording on' : 'recording off',
                  ...(reads.data ? [plural(reads.data.summary.total, 'open')] : []),
                ].join(' · '),
                collapsible: artifact.readership_enabled ? ('open' as const) : ('closed' as const),
                body: (
                  <AnalyticsSection
                    client={client}
                    artifactId={artifactId}
                    recording={Boolean(artifact.readership_enabled)}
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
                    artifact={{ id: artifactId, title: artifact.title ?? '' }}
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
                  meta: (watches.data ?? []).length > 0 ? 'Watching' : undefined,
                  collapsible: 'closed' as const,
                  body: (
                    <WatchSection
                      client={client}
                      apiClient={api}
                      artifact={{ id: artifactId, title: artifact.title ?? '' }}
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
                body: <TransferSection client={client} artifactId={artifactId} />,
              },
            ]
          : []),
      ]
    },
    children: page.data ? (
      <>
        {redesigned ? (
          <LeaveGuard
            dirty={settings.dirty || sharing.dirty || sharing.busy || commentRulesDirty}
            tabParam="page"
          />
        ) : (
          settings.guard
        )}
        {settingsAvailable && (
          <SettingsPanel
            section={settingsSection}
            sections={settings.sections(page.data.artifact, page.data.context, brand)}
            onChange={changeSettings}
            confirming={settingsNavigation !== null}
            dirty={settings.dirty}
            final={page.data.artifact.status === 'final'}
            busy={lifecycle.isPending}
            onChangeStatus={(status) => lifecycle.mutate(status)}
          />
        )}
        {settingsNavigation && (
          <ConfirmAction
            open
            title="Discard unsaved settings?"
            body="Your changes have not been saved. Discard them to continue."
            confirmLabel="Discard changes"
            cancelLabel="Keep editing"
            tone="danger"
            busy={false}
            onCancel={() => setSettingsNavigation(null)}
            onConfirm={() => {
              setSettingsSection(settingsNavigation.section)
              settingsNavigation.after?.()
              setSettingsNavigation(null)
            }}
          />
        )}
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
            body="Readers must enter this to open the link."
            label="Password"
            confirmLabel="Save"
            busy={password.isPending}
            error={problem}
            onCancel={() => setPrompt(null)}
            onConfirm={(value) => password.mutate(value)}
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
