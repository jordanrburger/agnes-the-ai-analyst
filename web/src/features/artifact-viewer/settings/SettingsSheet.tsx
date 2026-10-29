import { useQuery } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { SideNav, SidePanel, StateView } from '../../../patterns'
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

type SectionId =
  | 'general'
  | 'comments'
  | 'readers'
  | 'data'
  | 'activity'
  | 'automations'
  | 'ownership'

const TARGET_SECTION: Record<string, SectionId> = {
  'pd-sheet': 'general',
  'pd-reach': 'general',
  'pd-settings': 'general',
  lifecycle: 'general',
  'pd-access': 'comments',
  'pd-readers': 'readers',
  'pd-chat': 'readers',
  'pd-data': 'data',
  'pd-analytics': 'activity',
  'pd-notifications': 'automations',
  'pd-transfer': 'ownership',
}

export function sectionFor(target: string | null): SectionId {
  return (target && TARGET_SECTION[target]) || 'general'
}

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
  const [section, setSection] = useState<SectionId>(() => sectionFor(target))
  useEffect(() => {
    setSection(sectionFor(target))
  }, [target])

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
  const items: { id: SectionId; label: string; hint?: string; body: ReactNode }[] = []
  if (a) {
    items.push({
      id: 'general',
      label: 'General',
      hint: a.status === 'final' ? 'Final' : a.status === 'trashed' ? 'In trash' : 'Draft',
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
                onShare={onShare}
                onData={() => setSection('data')}
              />
            </div>
          )}
          {editable && ctx && (
            <div id="sheet-pd-settings">
              <LifecycleSection api={api} id={id} a={a} ctx={ctx} owner={owner} />
            </div>
          )}
        </>
      ),
    })
    items.push({
      id: 'comments',
      label: 'Comments',
      hint: a.comments_open ? 'Anyone who can open it' : 'Commenters and Editors',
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
        hint: a.reader_menu === false ? 'No document menu' : 'Document menu on',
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
        hint: (a.data_mode ?? 'none') === 'none' ? 'Off' : 'On',
        body: (
          <div id="sheet-pd-data">
            <DataSection
              api={api}
              id={id}
              settings={dataSettings.data}
              ctx={ctx}
              isAdmin={isAdmin}
            />
          </div>
        ),
      })
    }
    if (manage)
      items.push({
        id: 'activity',
        label: 'Activity',
        hint: a.readership_enabled ? 'Recording opens' : 'Not recorded',
        body: (
          <div id="sheet-pd-analytics">
            <AnalyticsSection api={api} id={id} enabled={a.readership_enabled === true} />
          </div>
        ),
      })
    if (!trashed || manage)
      items.push({
        id: 'automations',
        label: 'Automations',
        hint: 'Webhooks and watches',
        body: (
          <div id="sheet-pd-notifications">
            <NotificationsSection
              api={api}
              id={id}
              title={a.title || 'Untitled artifact'}
              manager={manage && (a.owner_user_id === me || !isAdmin)}
              trashed={trashed}
            />
          </div>
        ),
      })
    if (isAdmin)
      items.push({
        id: 'ownership',
        label: 'Ownership',
        body: (
          <div id="sheet-pd-transfer">
            <TransferSection api={api} id={id} />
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
        title="Settings"
        subtitle={a?.title ?? undefined}
        onOpenChange={(open) => !open && onClose()}
      >
        {artifact.isError ? (
          <StateView state="failed" message="Settings couldn’t be loaded." />
        ) : !ready || !a ? (
          <StateView state="loading" message="Loading settings…" />
        ) : (
          <div className="settings-sheet">
            <div className="settings-sheet__nav">
              <SideNav
                title="Settings"
                label="Settings sections"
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
