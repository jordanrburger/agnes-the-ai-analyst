import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import type { ApiClient } from '../../../api/client'
import { SidePanel, StateView } from '../../../patterns'
import { AnalyticsSection, NotificationsSection, TransferSection } from './OtherSections'
import { DataSection } from './DataSection'
import type { ArtifactWithSettings, DataSettings } from './model'
import {
  ChatSection,
  CommentRulesSection,
  LifecycleSection,
  ReachSection,
  ReadersSection,
} from './sections'

export const SHEET_TARGETS = [
  'pd-sheet',
  'pd-reach',
  'pd-access',
  'pd-settings',
  'lifecycle',
  'pd-readers',
  'pd-chat',
  'pd-data',
  'pd-analytics',
  'pd-notifications',
  'pd-transfer',
] as const

export function SettingsSheet({
  api,
  id,
  me,
  target,
  onClose,
  onShare,
}: {
  api: ApiClient
  id: string
  me: string | null
  target: string | null
  onClose: () => void
  onShare: () => void
}) {
  const path = { artifact_id: id }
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
  const manage = ['manage', 'owner', 'admin'].includes(level)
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
  const ctx = artifact.data?.settings ?? null
  const ready = !!artifact.data && (!editable || (!!ctx && dataSettings.isSuccess))

  useEffect(() => {
    if (!ready || !target || target === 'pd-sheet') return
    const anchor = target === 'lifecycle' ? 'pd-settings' : target
    window.setTimeout(() => {
      const node = document.getElementById(`sheet-${anchor}`)
      node?.scrollIntoView({ block: 'start' })
      node
        ?.querySelector<HTMLElement>(
          'input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])',
        )
        ?.focus({ preventScroll: true })
    }, 150)
  }, [ready, target])

  const a = artifact.data
  return (
    <>
      <SidePanel
        open
        size="wide"
        title="Settings"
        subtitle={a?.title ?? undefined}
        onOpenChange={(open) => !open && onClose()}
      >
        {artifact.isError ? (
          <StateView state="failed" message="Settings couldn’t be loaded." />
        ) : !ready || !a ? (
          <StateView state="loading" message="Loading settings…" />
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-6">
            {ctx && (
              <div id="sheet-pd-reach">
                <ReachSection
                  ctx={ctx}
                  owner={owner}
                  manage={manage}
                  trashed={trashed}
                  isAdmin={isAdmin}
                  onShare={onShare}
                />
              </div>
            )}
            <div id="sheet-pd-access">
              <CommentRulesSection api={api} id={id} a={a} editable={editable} />
            </div>
            {editable && ctx && (
              <>
                <div id="sheet-pd-settings">
                  <LifecycleSection api={api} id={id} a={a} ctx={ctx} owner={owner} />
                </div>
                <div id="sheet-pd-readers">
                  <ReadersSection api={api} id={id} a={a} ctx={ctx} />
                </div>
                <div id="sheet-pd-chat">
                  <ChatSection api={api} id={id} a={a} ctx={ctx} />
                </div>
                <div id="sheet-pd-data">
                  <DataSection
                    api={api}
                    id={id}
                    settings={dataSettings.data}
                    ctx={ctx}
                    isAdmin={isAdmin}
                  />
                </div>
              </>
            )}
            {manage && (
              <div id="sheet-pd-analytics">
                <AnalyticsSection api={api} id={id} enabled={a.readership_enabled === true} />
              </div>
            )}
            {(!trashed || manage) && (
              <div id="sheet-pd-notifications">
                <NotificationsSection
                  api={api}
                  id={id}
                  title={a.title || 'Untitled artifact'}
                  manager={manage && (a.owner_user_id === me || !isAdmin)}
                  trashed={trashed}
                />
              </div>
            )}
            {isAdmin && (
              <div id="sheet-pd-transfer">
                <TransferSection api={api} id={id} />
              </div>
            )}
          </div>
        )}
      </SidePanel>
    </>
  )
}
