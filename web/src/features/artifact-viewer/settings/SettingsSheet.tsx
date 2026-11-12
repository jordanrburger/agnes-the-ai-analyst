import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { SideNav, SidePanel, StateView } from '../../../patterns'
import { KEYS, artifactDetailApi } from '../../artifact-detail/api'
import { PagesSection } from '../../artifact-detail/PagesSection'
import { SpaceSettings } from './SpaceSettings'
import {
  AnalyticsRows,
  OwnershipRows,
  WebhookRows,
  type OwnershipActions,
} from './EngagementSections'
import { useRouteContext } from '@tanstack/react-router'
import { NotificationsSection, TransferSection } from './OtherSections'
import { OwnerTransferControl } from '../../ownership-transfer/OwnerTransferControl'
import { DataSection } from './DataSection'
import { About, Related, Summary, Tags, type DetailsContext } from '../DetailsPanel'
import { VersionsBody, type VersionsContext } from '../VersionsPanel'
import type { ArtifactWithSettings, DataSettings } from './model'
import {
  ChatSection,
  CommentRulesSection,
  LifecycleSection,
  ReachSection,
  ReadersSection,
} from './sections'
import { pluralize } from '../../../patterns/pluralize'

export const SHEET_TARGETS = [
  'pd-sheet',
  'pd-reach',
  'pd-access',
  'pd-settings',
  'lifecycle',
  'pd-status',
  'pd-valid-until',
  'pd-readers',
  'pd-chat',
  'pd-data',
  'pd-analytics',
  'pd-notifications',
  'pd-transfer',
  'pd-details',
  'pd-summary',
  'pd-tags',
  'pd-related',
  'pd-connections-section',
  'pd-versions',
  'pd-space',
  'pd-pages',
  'pd-links',
] as const

type SectionId =
  | 'general'
  | 'space'
  | 'pages'
  | 'details'
  | 'versions'
  | 'comments'
  | 'readers'
  | 'data'
  | 'activity'
  | 'automations'
  | 'ownership'

const TARGET_SECTION: Record<string, SectionId> = {
  'pd-sheet': 'general',
  'pd-links': 'general',
  'pd-reach': 'general',
  'pd-settings': 'general',
  lifecycle: 'general',
  'pd-status': 'general',
  'pd-valid-until': 'general',
  'pd-access': 'general',
  'pd-readers': 'readers',
  'pd-chat': 'readers',
  'pd-data': 'data',
  'pd-analytics': 'activity',
  'pd-notifications': 'automations',
  'pd-transfer': 'ownership',
  'pd-details': 'details',
  'pd-summary': 'details',
  'pd-tags': 'details',
  'pd-related': 'details',
  'pd-connections-section': 'details',
  'pd-versions': 'versions',
  'pd-space': 'space',
  'pd-pages': 'pages',
}

export function sectionFor(target: string | null): SectionId {
  return (target && TARGET_SECTION[target]) || 'general'
}

const TARGET_FIELD: Record<string, { anchor: string; label: string }> = {
  lifecycle: { anchor: 'pd-settings', label: 'Valid until' },
  'pd-status': { anchor: 'pd-settings', label: 'Status' },
  'pd-valid-until': { anchor: 'pd-settings', label: 'Valid until' },
}

const FOCUSABLE =
  'input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])'

const TARGET_ANCHOR: Record<string, string> = {
  'pd-access': 'pd-reach',
  'pd-details': 'pd-summary',
  'pd-connections-section': 'pd-related',
}

export function focusSheetTarget(target: string, root: ParentNode = document): HTMLElement | null {
  const field = TARGET_FIELD[target]
  const node = root.querySelector<HTMLElement>(
    `#sheet-${field?.anchor ?? TARGET_ANCHOR[target] ?? target}`,
  )
  if (!node) return null
  const label = field
    ? Array.from(node.querySelectorAll('label')).find((l) => l.textContent?.trim() === field.label)
    : undefined
  const named = label?.htmlFor ? node.querySelector<HTMLElement>(`[id="${label.htmlFor}"]`) : null
  ;(named?.closest<HTMLElement>('.setting-row') ?? node).scrollIntoView({
    block: named ? 'center' : 'start',
  })
  if (!field) return null
  const control =
    named && !named.matches(':disabled') ? named : node.querySelector<HTMLElement>(FOCUSABLE)
  control?.focus({ preventScroll: true })
  return control
}

export function SettingsSheet({
  api,
  id,
  me,
  target,
  onClose,
  onShare,
  details,
  versions,
  canManage,
  spacePath = [],
  page,
  ownership,
}: {
  ownership?: OwnershipActions
  canManage?: boolean
  spacePath?: string[]
  page?: string
  details?: DetailsContext
  versions?: { ctx: VersionsContext; count: number; head: number | null }
  api: ApiClient
  id: string
  me: string | null
  target: string | null
  onClose: () => void
  onShare: () => void
}) {
  const path = { artifact_id: id }
  const agentProfiles =
    useRouteContext({ from: '__root__' }).bootstrap.flags?.guards.agent_profiles !== false
  const artifact = useQuery({
    queryKey: ['artifact-viewer', id, 'settings'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/artifacts/{artifact_id}', {
        params: { path, query: { include: 'settings' } },
      } as never)
      if (error || !response.ok) throw new Error('Settings couldn’t be loaded.')
      return data as unknown as ArtifactWithSettings
    },
  })
  const viewer = artifact.data?.viewer
  const level = viewer?.level ?? 'read'
  const manage = canManage ?? ['manage', 'owner', 'admin'].includes(level)
  const owner = ['owner', 'admin'].includes(level)
  const isAdmin = viewer?.is_admin === true
  const trashed = artifact.data?.status === 'trashed'
  const editable = manage && !trashed
  const dataSettings = useQuery({
    queryKey: ['artifact-viewer', id, 'data-settings'],
    queryFn: async () => {
      const { data, error, response } = await api.GET(
        '/api/artifacts/{artifact_id}/data-settings',
        {
          params: { path },
        } as never,
      )
      if (error || !response.ok) throw new Error('Data settings couldn’t be loaded.')
      return data as unknown as DataSettings
    },
    enabled: editable,
  })
  const pageContext = useQuery({
    queryKey: KEYS.context(id),
    queryFn: () => artifactDetailApi(api).context(id),
    enabled: !!artifact.data,
  })
  const appearsIn = useQuery({
    queryKey: ['artifact-detail', id, 'spaces'],
    queryFn: () => artifactDetailApi(api).spaces(id),
    enabled: !!pageContext.data?.knowledge_spaces_enabled && !manage && !trashed,
  })
  const [pageSel, setPageSel] = useState(() => {
    const q = new URLSearchParams(window.location.search)
    const version = Number(q.get('page_version'))
    return {
      id: q.get('page') ?? undefined,
      version: Number.isInteger(version) && version > 0 ? version : undefined,
    }
  })
  useEffect(() => {
    if (page)
      setPageSel((current) => (current.id === page ? current : { id: page, version: undefined }))
  }, [page])
  const selectPage = (next: string | undefined) => {
    setPageSel({ id: next, version: undefined })
    const url = new URL(window.location.href)
    url.searchParams.delete('page_version')
    if (next) url.searchParams.set('page', next)
    else url.searchParams.delete('page')
    window.history.replaceState(window.history.state, '', url)
  }
  const ctx = artifact.data?.settings ?? null
  const ready = !!artifact.data && (!editable || !!ctx)
  const [section, setSection] = useState<SectionId>(() => sectionFor(target))
  useEffect(() => {
    setSection(sectionFor(target))
  }, [target])

  useEffect(() => {
    if (!ready || !target || target === 'pd-sheet') return
    window.setTimeout(() => focusSheetTarget(target), 150)
  }, [ready, target])

  const a = artifact.data
  const items: { id: SectionId; label: string; hint?: string; body: ReactNode }[] = []
  if (a) {
    items.push({
      id: 'general',
      label: 'General',
      hint: a.status === 'final' ? 'Final' : a.status === 'trashed' ? 'In trash' : undefined,
      body: (
        <>
          {ctx && (
            <div id="sheet-pd-reach">
              <ReachSection
                ctx={ctx}
                owner={owner}
                manage={manage}
                trashed={trashed}
                isAdmin={isAdmin}
                groups={pageContext.data?.shared_groups}
                onShare={onShare}
                onData={() => setSection('data')}
              />
            </div>
          )}
          {editable && ctx && (
            <div id="sheet-pd-settings">
              <LifecycleSection
                api={api}
                id={id}
                a={a}
                ctx={ctx}
                owner={owner}
                lastValidDay={pageContext.data?.settings_redesign_enabled === true}
                agentProfiles={agentProfiles}
              />
            </div>
          )}
        </>
      ),
    })
    const spaces = pageContext.data
    const finalEditable = spaces?.settings_redesign_enabled === true
    if (spaces?.knowledge_spaces_enabled && !trashed) {
      const detailApi = artifactDetailApi(api)
      const appears = appearsIn.data?.data.length ?? 0
      if (manage || spaces.is_space || appears > 0)
        items.push({
          id: 'space',
          label: 'Space',
          hint: spaces.is_space
            ? 'A space'
            : appears > 0
              ? `In ${pluralize(appears, 'space')}`
              : undefined,
          body: (
            <div id="sheet-pd-space">
              <SpaceSettings
                api={api}
                id={id}
                isSpace={spaces.is_space}
                manage={manage}
                spacePath={spacePath}
              />
            </div>
          ),
        })
      if ((manage && (finalEditable || a.status !== 'final')) || spaces.has_pages)
        items.push({
          id: 'pages',
          label: 'Pages',
          hint: undefined,
          body: (
            <div id="sheet-pd-pages">
              <PagesSection
                client={detailApi}
                artifactId={id}
                canEdit={manage && (finalEditable || a.status !== 'final')}
                pageId={pageSel.id}
                pageVersion={pageSel.version}
                readerEnabled={spaces.space_reader_enabled}
                treeEnabled={spaces.confluence_import_enabled}
                readerUrl={a.url}
                spacePath={spacePath}
                viewHints={{}}
                onSelectPage={selectPage}
              />
            </div>
          ),
        })
    }
    if (details)
      items.push({
        id: 'details',
        label: 'Details',
        hint: undefined,
        body: (
          <>
            <div id="sheet-pd-summary">
              <Summary ctx={details} />
            </div>
            <div id="sheet-pd-related">
              <Related ctx={details} />
            </div>
            <About ctx={details} />
            <div id="sheet-pd-tags">
              <Tags ctx={details} />
            </div>
          </>
        ),
      })
    if (versions)
      items.push({
        id: 'versions',
        label: 'Versions',
        hint:
          versions.head === null
            ? 'None published'
            : versions.count > 1
              ? `${versions.count} versions`
              : undefined,
        body: (
          <div id="sheet-pd-versions">
            <VersionsBody ctx={versions.ctx} />
          </div>
        ),
      })
    items.push({
      id: 'comments',
      label: 'Comments',
      hint: a.comments_open ? undefined : 'Commenters and Editors only',
      body: (
        <div id="sheet-pd-access">
          <CommentRulesSection api={api} id={id} a={a} editable={editable} />
        </div>
      ),
    })
    if (editable && ctx) {
      items.push({
        id: 'readers',
        label: 'Reader view',
        hint: a.reader_menu === false ? 'No document menu' : undefined,
        body: (
          <>
            <div id="sheet-pd-readers">
              <ReadersSection api={api} id={id} a={a} ctx={ctx} />
            </div>
            <div id="sheet-pd-chat">
              <ChatSection api={api} id={id} a={a} ctx={ctx} />
            </div>
          </>
        ),
      })
      items.push({
        id: 'data',
        label: 'Live data',
        hint: (a.data_mode ?? 'none') === 'none' ? undefined : 'On',
        body: (
          <div id="sheet-pd-data">
            {dataSettings.isError ? (
              <StateView
                state="failed"
                message="Live data settings couldn’t be loaded."
                action={
                  <Button
                    variant="secondary"
                    size="small"
                    onClick={() => void dataSettings.refetch()}
                  >
                    Try again
                  </Button>
                }
              />
            ) : dataSettings.isPending ? (
              <StateView state="loading" message="Loading live data…" />
            ) : (
              <DataSection
                api={api}
                id={id}
                settings={dataSettings.data}
                ctx={ctx}
                isAdmin={isAdmin}
              />
            )}
          </div>
        ),
      })
    }
    if (manage)
      items.push({
        id: 'activity',
        label: 'Analytics',
        hint: a.readership_enabled ? 'Recording opens' : undefined,
        body: (
          <div id="sheet-pd-analytics">
            <AnalyticsRows
              api={api}
              id={id}
              recording={a.readership_enabled === true}
              publicUrl={a.visibility === 'public' ? (a.url ?? null) : null}
              onShare={onShare}
            />
          </div>
        ),
      })
    if (!trashed || manage)
      items.push({
        id: 'automations',
        label: manage && (a.owner_user_id === me || !isAdmin) ? 'Webhooks' : 'Watching',
        hint: undefined,
        body: (
          <div id="sheet-pd-notifications">
            {manage && (a.owner_user_id === me || !isAdmin) ? (
              <WebhookRows
                api={api}
                id={id}
                title={a.title ?? ''}
                trashed={trashed}
                agentProfiles={agentProfiles}
                finalEvents={pageContext.data?.settings_redesign_enabled === true}
              />
            ) : (
              <NotificationsSection api={api} id={id} trashed={trashed} />
            )}
          </div>
        ),
      })
    if (manage && ownership)
      items.push({
        id: 'ownership',
        label: 'Ownership',
        hint: trashed ? 'In trash' : undefined,
        body: (
          <div id="sheet-pd-transfer">
            <OwnershipRows
              actions={ownership}
              hasPassword={a.has_password === true}
              isPublic={a.visibility === 'public'}
              trashed={trashed}
              owner={owner}
              hasLink={Boolean(a.url)}
              transfer={
                owner || isAdmin ? (
                  <>
                    {owner && (
                      <OwnerTransferControl
                        api={api}
                        artifactId={id}
                        ownerId={a.owner_user_id}
                        offer={a.ownership_transfer ?? null}
                        canOffer={!trashed}
                      />
                    )}
                    {isAdmin && (
                      <TransferSection api={api} id={id} dataMode={a?.data_mode ?? null} />
                    )}
                  </>
                ) : undefined
              }
            />
          </div>
        ),
      })
    else if (isAdmin)
      items.push({
        id: 'ownership',
        label: 'Ownership',
        body: (
          <div id="sheet-pd-transfer">
            <TransferSection api={api} id={id} dataMode={a?.data_mode ?? null} />
          </div>
        ),
      })
  }
  const shown = items.find((i) => i.id === section) ?? items[0]
  return (
    <>
      <SidePanel
        open
        size="wide"
        title={manage ? 'Settings' : 'Details'}
        subtitle={a?.title ?? undefined}
        onOpenChange={(open) => !open && onClose()}
      >
        {artifact.isError ? (
          <StateView
            state="failed"
            action={
              <Button variant="secondary" size="small" onClick={() => void artifact.refetch()}>
                Try again
              </Button>
            }
            message={`${manage ? 'Settings' : 'Details'} couldn’t be loaded.`}
          />
        ) : !ready || !a ? (
          <StateView state="loading" message={manage ? 'Loading settings…' : 'Loading…'} />
        ) : (
          <div className="settings-sheet">
            <div className="settings-sheet__nav">
              <SideNav
                title={manage ? 'Settings' : 'Details'}
                label="Sections"
                items={items.map(({ id: key, label, hint }) => ({ id: key, label, hint }))}
                current={shown?.id ?? 'general'}
                onSelect={(next) => setSection(next as SectionId)}
              />
            </div>
            <div className="settings-sheet__pane" key={shown?.id}>
              {shown?.body}
            </div>
          </div>
        )}
      </SidePanel>
    </>
  )
}
