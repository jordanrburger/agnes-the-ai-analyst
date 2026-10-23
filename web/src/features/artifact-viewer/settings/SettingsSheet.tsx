import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import { ConfirmAction, SidePanel, StateView } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import { AnalyticsSection, NotificationsSection, TransferSection } from './OtherSections'
import { DataSection } from './DataSection'
import {
  dataPut,
  dirtySections,
  initialDraft,
  settingsPatch,
  type ArtifactWithSettings,
  type DataSettings,
  type Draft,
  type SectionId,
} from './model'
import {
  ChatSection,
  CommentRulesSection,
  LifecycleSection,
  LinksSection,
  ReachSection,
  ReadersSection,
} from './sections'

export const SHEET_TARGETS = [
  'pd-sheet',
  'pd-reach',
  'pd-access',
  'pd-links',
  'pd-settings',
  'lifecycle',
  'pd-readers',
  'pd-chat',
  'pd-data',
  'pd-analytics',
  'pd-notifications',
  'pd-transfer',
] as const

const SECTION_ANCHOR: Record<SectionId, string> = {
  access: 'pd-access',
  lifecycle: 'pd-settings',
  readers: 'pd-readers',
  chat: 'pd-chat',
  data: 'pd-data',
}

function errorText(error: unknown, fallback: string): string {
  const d = (error as { detail?: unknown } | undefined)?.detail
  if (typeof d === 'string') return d
  if (d && typeof d === 'object' && 'message' in d) {
    const x = d as { message: unknown; hint?: unknown }
    return x.hint ? `${String(x.message)} (${String(x.hint)})` : String(x.message)
  }
  return fallback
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
  const queryClient = useQueryClient()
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
  const base = useMemo(
    () => (artifact.data && ctx ? initialDraft(artifact.data, ctx, dataSettings.data) : null),
    [artifact.data, ctx, dataSettings.data],
  )
  const [draft, setDraft] = useState<Draft | null>(null)
  const lastBase = useRef<Draft | null>(null)
  useEffect(() => {
    if (!base) return
    const previous = lastBase.current
    lastBase.current = base
    setDraft((cur) => (!cur || !previous || dirtySections(cur, previous).length === 0 ? base : cur))
  }, [base])
  const set = (patch: Partial<Draft>) => setDraft((cur) => (cur ? { ...cur, ...patch } : cur))
  const dirty = draft && base ? dirtySections(draft, base) : []
  const [problem, setProblem] = useState<{ section: SectionId | null; message: string } | null>(
    null,
  )
  const [discarding, setDiscarding] = useState(false)
  const body = useRef<HTMLDivElement | null>(null)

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

  const save = useMutation({
    mutationFn: async () => {
      if (!draft || !base || !ctx) return
      const patch = settingsPatch(draft, base, {
        remindEnforced: artifact.data?.expiry_reminder_enforced === true,
        menuKeys: ctx.reader_menu_items.map((i) => i.key),
      })
      if (patch.problem) throw patch.problem
      const data = dataPut(draft, base, {
        hasAccounts: ctx.backing_accounts.length > 0,
        remoteShown: ctx.remote_tables_available && draft.data_mode !== 'none',
      })
      if (data.problem) throw data.problem
      const saved: string[] = []
      if (Object.keys(patch.body).length > 0) {
        const { error, response } = await api.PATCH('/api/artifacts/{artifact_id}', {
          params: { path },
          body: patch.body,
        } as never)
        if (error || !response.ok)
          throw {
            section: null,
            message: `Nothing was saved. ${errorText(error, 'The settings couldn’t be saved.')}`,
          }
        saved.push('settings')
      }
      if (data.body) {
        const { error, response } = await api.PUT('/api/artifacts/{artifact_id}/data-settings', {
          params: { path },
          body: data.body,
        } as never)
        if (error || !response.ok)
          throw {
            partial: saved.length > 0,
            section: 'data' as SectionId,
            message: `${saved.length ? 'The other changes were saved, but the data settings weren’t.' : 'Nothing was saved.'} ${errorText(error, 'Could not save data settings.')}`,
          }
      }
    },
    meta: { errorShownInline: true },
    onMutate: () => setProblem(null),
    onSuccess: async () => {
      toast.success('Settings saved')
      await queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id] })
    },
    onError: (e) => {
      const p = e as { section?: SectionId | null; message?: string; partial?: boolean }
      if (p.partial) void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id] })
      setProblem({
        section: p.section ?? null,
        message: p.message ?? 'The settings couldn’t be saved.',
      })
      if (p.section)
        document
          .getElementById(`sheet-${SECTION_ANCHOR[p.section]}`)
          ?.scrollIntoView({ block: 'start' })
    },
  })

  const close = () => {
    if (save.isPending) return
    if (dirty.length > 0) setDiscarding(true)
    else onClose()
  }

  const footer = editable ? (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
      <span
        className={`tw:flex-1 tw:text-sm ${problem ? 'tw:text-destructive' : 'tw:text-muted-foreground'}`}
        role={problem ? 'alert' : 'status'}
      >
        {problem
          ? problem.message
          : save.isPending
            ? 'Saving…'
            : dirty.length > 0
              ? 'Unsaved changes'
              : 'Comments, lifecycle, readers, Ask and data save together with Save. The other sections apply at once.'}
      </span>
      <Button variant="invisible" onClick={close} disabled={save.isPending}>
        Cancel
      </Button>
      <Button disabled={dirty.length === 0 || save.isPending} onClick={() => save.mutate()}>
        {save.isPending ? 'Saving…' : 'Save'}
      </Button>
    </div>
  ) : undefined

  const a = artifact.data
  return (
    <>
      <SidePanel
        open
        size="wide"
        title="Settings"
        subtitle={a?.title ?? undefined}
        lockEscape={discarding}
        onOpenChange={(open) => !open && close()}
        footer={footer}
        bodyRef={body}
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
            {draft && (
              <div id="sheet-pd-access">
                <CommentRulesSection draft={draft} set={set} editable={editable} />
              </div>
            )}
            <div id="sheet-pd-links">
              <LinksSection a={a} />
            </div>
            {editable && draft && ctx && (
              <>
                <div id="sheet-pd-settings">
                  <LifecycleSection draft={draft} set={set} editable a={a} owner={owner} />
                </div>
                <div id="sheet-pd-readers">
                  <ReadersSection draft={draft} set={set} editable ctx={ctx} />
                </div>
                <div id="sheet-pd-chat">
                  <ChatSection draft={draft} set={set} editable ctx={ctx} />
                </div>
                <div id="sheet-pd-data">
                  <DataSection
                    api={api}
                    id={id}
                    draft={draft}
                    set={set}
                    ctx={ctx}
                    isAdmin={isAdmin}
                    savedMode={base?.data_mode ?? 'none'}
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
      {discarding && (
        <ConfirmAction
          open
          title="Discard your changes?"
          body="Nothing is saved yet. If you close now, the changes you made here are lost."
          confirmLabel="Discard"
          tone="danger"
          busy={false}
          onCancel={() => setDiscarding(false)}
          onConfirm={() => {
            setDiscarding(false)
            setDraft(base)
            onClose()
          }}
        />
      )}
    </>
  )
}
