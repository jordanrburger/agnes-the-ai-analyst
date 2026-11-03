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
  TagChip,
  type DetailPageProps,
  type OverflowMenuItem,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { copyText } from '../../patterns/useCopy'
import { MIN_LINK_PASSWORD_LENGTH, serverMessage } from './access'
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
import { CompareDialog } from './CompareDialog'
import { DataSection } from './DataSection'
import { dataMeta, isDataMode } from './data'
import { DecisionsSection } from './DecisionsSection'
import { PagesSection } from './PagesSection'
import { SpaceSection } from './SpaceSection'
import { SpaceContext } from './SpaceContext'
import { KnowledgeSection } from './KnowledgeSection'
import { LabelsSection } from './LabelsSection'
import {
  accessMeta,
  atLeast,
  spacePath,
  spaceManageHref,
  spaceReaderHref,
  spaceViewHints,
  listHref,
  metaLine,
  shareLinks,
  topicHref,
} from './model'
import { ReachCard } from './ReachCard'
import { ShareLinks } from './ShareLinks'
import { useFocusOnHash } from './useFocusOnHash'
import { useSettingsSections } from './useSettingsSections'
import { SummarySection } from './SummarySection'
import { TextPromptDialog } from './TextPromptDialog'
import { TransferSection } from './TransferSection'
import { VersionsSection } from './VersionsSection'
import { WatchSection } from './WatchSection'
import { WebhooksSection } from './WebhooksSection'
import { pluralize } from '../../patterns/pluralize'
import { humanError } from '../../api/errorMessages'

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
  space?: string
  space_path?: string
  space_position?: string
  space_offset?: string
  space_limit?: string
  space_q?: string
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

const subscriptionsMeta = (hooks: readonly unknown[] = [], watching: readonly unknown[] = []) =>
  hooks.length + watching.length > 0
    ? pluralize(hooks.length + watching.length, 'webhook')
    : undefined

const DECISIONS_ANCHOR = 'pd-decisions'

export function useArtifactDetailPage(
  api: ApiClient,
  artifactId: string,
  search: ArtifactDetailSearch,
  brand: string,
  instanceName: string,
  enabled = true,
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
  const settings = useSettingsSections(client, artifactId)
  const [confirm, setConfirm] = useState<ConfirmKind | null>(null)
  const [prompt, setPrompt] = useState<Prompt>(null)
  const [compare, setCompare] = useState<[number, number] | null>(null)
  const [problem, setProblem] = useState<string | undefined>()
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
    mutationFn: () => client.openEditor(artifactId),
    onSuccess: (copy) => {
      window.location.assign(`/artifacts/edit/${encodeURIComponent(copy.id)}`)
    },
    onError: (error) => toast(`Could not open the editor: ${humanError(error)}`, 'error'),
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
        'This page cannot be edited from here right now. It may be final, or editing may not be available to you.',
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
        ) : entry?.state === 'final' && can.manage ? (
          <Button
            variant="secondary"
            disabledReason="This page is final. Reopen it as a draft to edit it."
          >
            Reopen as draft to edit
          </Button>
        ) : undefined
      const menu: OverflowMenuItem[] = [
        ...links.map((link) => ({
          label: `Copy ${link.label} link`,
          onSelect: () => void copy(link.url),
        })),
        ...(context.ask_url ? [{ label: `Ask ${brand}`, href: context.ask_url }] : []),
        ...(can.owner && !can.trashed ? [{ label: 'Share…', href: '#pd-access' }] : []),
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
        subtitle: (
          <>
            A self-contained document at a stable link, with numbered versions and comments. Owned
            by <strong>{context.owner_label}</strong> · {metaLine(artifact, context).join(' · ')}
          </>
        ),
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
            <Button variant="secondary" onClick={() => void copy(openUrl ?? '')}>
              Copy link
            </Button>
          ) : undefined),
        menu,
        menuLabel: `More actions for ${artifact.title ?? 'this artifact'}`,
      }
    },
    notes: ({ artifact, context }) =>
      context.knowledge_spaces_enabled &&
      context.space_reader_enabled &&
      !abilities(artifact, context).trashed ? (
        contextPending ? (
          <StateView state="loading" message="Loading space navigation" />
        ) : (
          <SpaceContext
            client={client}
            artifactId={artifactId}
            spaceShareId={activePath.at(-1)}
            spacePath={activePath}
            isSpace={context.is_space}
            readerUrl={artifact.url}
          />
        )
      ) : null,
    aside: ({ artifact, context }) => {
      const systems = headSystemFacts(context)
      return [
        {
          id: 'pd-reach',
          title: 'Who sees what',
          body: (
            <ReachCard
              reach={context.reach}
              isPageAdmin={context.is_page_admin}
              canShare={atLeast(context.level, 'owner') && artifact.status !== 'trashed'}
              canChangeData={
                atLeast(context.level, 'manage') &&
                artifact.status !== 'trashed' &&
                Boolean(context.data_panel)
              }
            />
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
                id: 'pd-space',
                title: 'Spaces',
                collapsible: 'open' as const,
                body: contextPending ? (
                  <StateView state="loading" message="Loading space navigation" />
                ) : (
                  <SpaceSection
                    client={client}
                    artifactId={artifactId}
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
                    canEdit={can.manage && artifact.status !== 'final'}
                    pageId={search.page}
                    pageVersion={search.page_version}
                    readerEnabled={context.space_reader_enabled}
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
          title: 'People & access',
          meta: accessMeta(artifact, context),
          collapsible: 'open' as const,
          body: (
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
              canEditRules={can.manage && !can.trashed}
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
          body: (
            <VersionsSection
              versions={versions.data?.data}
              loading={versions.isPending}
              failed={versions.isError ? versions.error.message : null}
              head={head}
              canManage={can.manage}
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
                  ...(reads.data ? [pluralize(reads.data.summary.total, 'open')] : []),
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
        {settings.guard}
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
