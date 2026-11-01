import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  ConfirmAction,
  FactList,
  type Fact,
  StateView,
  Note,
  Timestamp,
  type DetailSection,
  type DetailPageProps,
  type OverflowMenuItem,
} from '../../patterns'
import { toast } from '../../patterns/toast'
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
import { CollectionContext } from './CollectionContext'
import { KnowledgeSection } from './KnowledgeSection'
import { LabelsSection } from './LabelsSection'
import {
  accessMeta,
  atLeast,
  collectionPath,
  collectionManageHref,
  collectionReaderHref,
  collectionViewHints,
  listHref,
  metaLine,
  plural,
  shareLinks,
} from './model'
import { ReachCard } from './ReachCard'
import { SharingEditor } from './SharingEditor'
import { SharingSummary } from './SharingSummary'
import { useArtifactSharing } from './useArtifactSharing'
import { ShareLinks } from './ShareLinks'
import { ArtifactSectionGroup } from './ArtifactSectionGroup'
import { validUntilDate } from './settings'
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
  version?: number
  page_version?: number
  page?: string
  collection?: string
  collection_path?: string
  collection_position?: string
  collection_offset?: string
  collection_limit?: string
  collection_q?: string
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
  const navigationEnabled = Boolean(
    page.data?.context.knowledge_spaces_enabled && page.data?.context.collection_reader_enabled,
  )
  const requestedPath = collectionPath(
    search.collection,
    search.collection_path,
    page.data?.artifact.share_id,
  )
  const ancestors = useQuery({
    queryKey: ['artifact-detail', artifactId, 'collection-path', requestedPath.join(',')],
    enabled: navigationEnabled && requestedPath.length > 0,
    queryFn: async () => {
      const result: Awaited<ReturnType<ArtifactDetailApi['collections']>>['data'] = []
      let childId = artifactId
      for (const shareId of [...requestedPath].reverse()) {
        try {
          const parents = await client.collections(childId)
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
  const activeAncestors = navigationEnabled ? (ancestors.data ?? []) : []
  const activePath = activeAncestors.map((parent) => parent.share_id!)
  const viewHints = collectionViewHints({ ...search })
  const contextualReaderUrl = (url: string | null | undefined) =>
    navigationEnabled
      ? collectionReaderHref(url, page.data?.artifact.url, activePath.at(-1), activePath, viewHints)
      : url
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
  const commentPreview = useQuery({
    queryKey: KEYS.comments(artifactId, 'open'),
    queryFn: () => client.comments(artifactId, 'open'),
    enabled: Boolean(page.data?.context.settings_redesign_enabled),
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
    client,
    artifactId,
    redesigned,
    Boolean(page.data?.context.is_owner),
  )
  const [confirm, setConfirm] = useState<ConfirmKind | null>(null)
  const [prompt, setPrompt] = useState<Prompt>(null)
  const [compare, setCompare] = useState<[number, number] | null>(null)
  const [problem, setProblem] = useState<string | undefined>()
  const [commentRulesDirty, setCommentRulesDirty] = useState(false)
  const [sectionOpen, setSectionOpen] = useState<Record<string, boolean>>({})
  const [decisionFocus, setDecisionFocus] = useState<{ id: string; at: number } | null>(null)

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
    notes: ({ artifact, context }) => {
      if (artifact.status === 'trashed') return null
      const expires = artifact.expires_at ? Date.parse(artifact.expires_at) : NaN
      const remaining = expires - Date.now()
      const reminder = (artifact.effective_expiry_reminder_days ?? 0) * 86400000
      const needsReview =
        context.settings_redesign_enabled && Number.isFinite(expires) && remaining <= reminder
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
              ? { label: 'Open artifact', href: artifact.url, target: '_blank' }
              : undefined,
        })
      const urgentNotes = items.length ? <Note items={byUrgency(items)} /> : null
      if (!context.knowledge_spaces_enabled || !context.collection_reader_enabled)
        return urgentNotes
      if (contextPending)
        return (
          <>
            {urgentNotes}
            <StateView state="loading" message="Loading collection navigation" />
          </>
        )
      return (
        <CollectionContext
          client={client}
          artifactId={artifactId}
          collectionShareId={activePath.at(-1)}
          collectionPath={activePath}
          isCollection={context.is_collection}
          readerUrl={artifact.url}
          notes={items}
        />
      )
    },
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
          ? [{ label: 'Settings…', href: '#lifecycle' }]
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
          href: collectionManageHref(parent.id, activePath[index - 1], activePath.slice(0, index)),
        })),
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
              {
                label: 'Status',
                value:
                  artifact.status === 'final'
                    ? artifact.expires_at && Date.parse(artifact.expires_at) <= Date.now()
                      ? 'Final · Check validity'
                      : 'Final · Ready for use'
                    : artifact.status === 'trashed'
                      ? 'In trash'
                      : 'Draft',
              },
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
            <AppLink href={openUrl ?? artifact.url} target="_blank" rel="noopener">
              Open ↗
            </AppLink>
          </Button>
        ) : undefined,
        secondaryAction:
          editAction ??
          (artifact.url && !contextPending ? (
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
      if (context.settings_redesign_enabled)
        return [
          ...(inlineSharing && sharing.dirty
            ? [
                {
                  id: 'pd-saved-access',
                  title: '',
                  frame: false,
                  body: <SharingSummary sharing={sharing} />,
                },
              ]
            : []),
          {
            id: 'pd-identity',
            title: 'About this artifact',
            body: (
              <FactList
                facts={[
                  { label: 'Owner', value: context.owner_label },
                  {
                    label: 'Your access',
                    value: {
                      read: 'Reader',
                      contribute: 'Commenter',
                      manage: 'Editor',
                      owner: 'Owner',
                      admin: 'Admin',
                    }[context.level],
                  },
                  {
                    label: 'Created',
                    value: <Timestamp value={artifact.created_at} mode="absolute" dateOnly />,
                  },
                ]}
              />
            ),
          },
          {
            id: 'pd-tags',
            title: 'My labels',
            body: (
              <LabelsSection
                client={client}
                artifactId={artifactId}
                labels={context.my_tags}
                trashed={artifact.status === 'trashed'}
                onSaved={refresh}
              />
            ),
          },
          ...(artifact.status !== 'trashed'
            ? [
                {
                  id: 'pd-watch',
                  title: 'Watching',
                  body: (
                    <div
                      id={
                        atLeast(context.level, 'manage') &&
                        (context.is_owner || !context.is_page_admin)
                          ? undefined
                          : 'pd-notifications'
                      }
                    >
                      <WatchSection
                        client={client}
                        apiClient={api}
                        artifact={{ id: artifactId, title: artifact.title ?? '' }}
                      />
                    </div>
                  ),
                },
              ]
            : []),
          ...(systems.length > 0
            ? [{ id: 'pd-systems', title: 'Systems', body: <FactList facts={systems} /> }]
            : []),
        ]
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
                id: 'pd-collection',
                title: 'Artifact Collections',
                collapsible:
                  context.settings_redesign_enabled && !context.is_collection
                    ? ('closed' as const)
                    : ('open' as const),
                body: contextPending ? (
                  <StateView state="loading" message="Loading collection navigation" />
                ) : (
                  <CollectionSection
                    client={client}
                    artifactId={artifactId}
                    enabled={context.is_collection}
                    collectionShareId={artifact.share_id}
                    ancestorPath={activePath}
                    readerEnabled={context.collection_reader_enabled}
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
                  <StateView state="loading" message="Loading collection navigation" />
                ) : (
                  <PagesSection
                    client={client}
                    artifactId={artifactId}
                    canEdit={
                      can.manage &&
                      (context.settings_redesign_enabled || artifact.status !== 'final')
                    }
                    pageId={search.page}
                    pageVersion={search.page_version}
                    readerEnabled={context.collection_reader_enabled}
                    readerUrl={artifact.url}
                    collectionPath={activePath}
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
          body: inlineSharing ? (
            <SharingEditor
              sharing={sharing}
              ownerLabel={context.owner_label}
              brand={instanceName}
              summaryInEditor
            />
          ) : (
            <AccessSection
              api={api}
              client={client}
              artifact={artifact}
              groups={context.shared_groups ?? []}
              people={context.shared_people ?? []}
              peopleCount={context.shared_people_count}
              ownerLabel={context.owner_label}
              brand={instanceName}
              publicLinks={context.public_links}
              canShare={can.owner && !can.trashed}
              canEditRules={can.manage && !can.trashed && !redesigned}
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
        ...(redesigned && can.manage && !can.trashed
          ? [
              {
                id: 'pd-comment-settings',
                title: 'Collaboration permissions',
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
      if (!context.settings_redesign_enabled) return sections
      const select = (...ids: string[]) =>
        ids.flatMap((id) => sections.filter((section) => section.id === id))
      const group = (
        id: string,
        title: string,
        members: DetailSection[],
        meta?: DetailSection['meta'],
        inline = false,
      ): DetailSection[] =>
        members.length
          ? [
              ...(!inline && id !== 'pd-integrations'
                ? [{ id: `${id}-heading`, title, frame: false, body: null }]
                : []),
              {
                id,
                title: inline
                  ? title
                  : id === 'pd-work-history'
                    ? 'Discussion, decisions & history'
                    : id === 'pd-organization'
                      ? 'Pages, collections & knowledge'
                      : title,
                meta,
                collapsible: 'closed',
                open: sectionOpen[id] ?? false,
                onOpenChange: (open) =>
                  setSectionOpen((current) =>
                    current[id] === open ? current : { ...current, [id]: open },
                  ),
                body: (
                  <ArtifactSectionGroup
                    id={id}
                    sections={members}
                    inline={inline}
                    onRequestOpen={() =>
                      setSectionOpen((current) =>
                        current[id] ? current : { ...current, [id]: true },
                      )
                    }
                  />
                ),
              },
            ]
          : []
      const sharingSections = select('pd-access').flatMap((section) =>
        group(
          'pd-access',
          'Sharing',
          [
            { ...section, id: 'pd-sharing-controls', title: 'Access', meta: undefined },
            ...select('pd-comment-settings', 'access-requests'),
          ],
          inlineSharing
            ? [
                sharing.savedSummary,
                ...(sharing.saved
                  ? sharing.saved.grants
                      .filter((grant) => !grant.removed && !grant.isEveryone)
                      .slice(0, 3)
                      .map(
                        (grant) =>
                          `${grant.name} · ${{ read: 'Reader', contribute: 'Commenter', manage: 'Editor' }[grant.level]}`,
                      )
                  : []),
                ...(sharing.dirty ? ['Unsaved changes'] : []),
              ].join(' · ')
            : context.reach.who.text,
          true,
        ),
      )
      const publication = select('lifecycle').map((section) => ({
        ...section,
        title: 'Publication & review',
        meta: (
          <>
            {artifact.status === 'final' ? 'Final' : 'Draft'} ·{' '}
            {artifact.expires_at ? (
              <>
                Valid until{' '}
                <Timestamp value={validUntilDate(artifact.expires_at)} mode="absolute" dateOnly />
              </>
            ) : (
              'No validity end date'
            )}
          </>
        ),
        collapsible: 'closed' as const,
        actions: (
          <Button
            variant="secondary"
            disabled={lifecycle.isPending || settings.dirty}
            onClick={() => lifecycle.mutate(artifact.status === 'final' ? 'draft' : 'final')}
          >
            {artifact.status === 'final' ? 'Mark as Draft' : 'Mark as Final'}
          </Button>
        ),
      }))
      const data = select('pd-data')
      const dataSection: DetailSection = {
        id: 'pd-data',
        title: 'Data',
        meta: context.reach.data.text,
        collapsible: 'closed',
        body: (
          <div className="tw:flex tw:flex-col tw:gap-4">
            <ReachCard
              reach={context.reach}
              isPageAdmin={context.is_page_admin}
              canShare={false}
              canChangeData={false}
              hideAudience
            />
            {data[0]?.body}
          </div>
        ),
      }
      const management = select('pd-notifications').filter(
        (section) => section.title === 'Webhooks',
      )
      return [
        ...(context.is_collection ? select('pd-collection') : []),
        ...sharingSections,
        ...group(
          'pd-reader-experience',
          'Reader experience',
          select('pd-readers', 'pd-chat'),
          select('pd-readers', 'pd-chat')
            .map((section) => section.meta)
            .filter(Boolean)
            .join(' · '),
          true,
        ),
        ...publication,
        dataSection,
        ...group(
          'pd-work-history',
          'Work & history',
          select('pd-comments-section', 'pd-decisions', 'pd-versions', 'pd-analytics'),
          <>
            {commentPreview.data?.data[0] ? (
              <>
                {commentPreview.data.data[0].author_name || 'A reader'}:{' '}
                {commentPreview.data.data[0].title || 'New comment'} ·{' '}
                <AppLink href="#pd-comments-section">Open comments</AppLink>
              </>
            ) : (
              `${context.threads_open} open comments`
            )}
            {versions.data ? ` · ${plural(versions.data.data.length, 'version')}` : ''}
          </>,
        ),
        ...group(
          'pd-organization',
          'Organization & maintenance',
          [
            ...select('pd-summary', 'pd-pages'),
            ...(!context.is_collection ? select('pd-collection') : []),
            ...select('pd-connections-section'),
          ],
          [
            context.has_pages ? 'Pages' : 'One page',
            context.is_collection ? 'Artifact Collection' : 'Collections and knowledge links',
          ].join(' · '),
        ),
        ...group(
          'pd-integrations',
          'Links, integrations & administration',
          [...select('pd-links'), ...management, ...select('pd-transfer')],
          'Link formats · Webhooks · Ownership',
        ),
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
