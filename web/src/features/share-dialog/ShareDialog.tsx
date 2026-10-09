import { AlertModal, Badge, Button, Combobox, Modal, Select } from '@keboola/design'
import { Lock, Search, Users } from '@keboola/design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type ComponentProps } from 'react'
import type { ApiClient } from '../../api/client'
import { useAppToast } from '../../components/Toaster'
import {
  addGroup,
  applyAct,
  availableGroups,
  buildRows,
  changeSummary,
  desiredGroupIds,
  friendlySaveError,
  groupName,
  LEVELS,
  newModel,
  noteLines,
  plural,
  savedToast,
  type Act,
  type Model,
  type OpenRequest,
  type Row,
  type ShareGroup,
  type ShareState,
  type Tone,
} from './model'

/* The Share dialog for agents and every Library item: a search to add a
   group, "Who can use it" with per-row actions, and a footer that says what
   Save will do. Nothing is written until Save. */

const C = {
  text: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textMuted: 'var(--ds-text-muted)',
  sunken: 'var(--ds-surface-sunken)',
  warnInk: 'var(--ds-accent-warn-ink)',
} as const

type BadgeColor = ComponentProps<typeof Badge>['color']
const BADGE: Record<Tone, BadgeColor> = {
  neutral: 'gray-inverse',
  info: 'blue-inverse',
  warn: 'amber-inverse',
  danger: 'orange-inverse',
}
const TILE: Record<Tone, { background: string; color: string }> = {
  neutral: { background: 'var(--ds-surface-sunken)', color: 'var(--ds-text-secondary)' },
  info: { background: 'var(--ds-accent-info-bg)', color: 'var(--ds-accent-info-ink)' },
  warn: { background: 'var(--ds-accent-warn-bg)', color: 'var(--ds-accent-warn-ink)' },
  danger: { background: 'var(--ds-accent-danger-bg)', color: 'var(--ds-accent-danger-ink)' },
}

export interface SavedResult {
  state: ShareState
  queued: boolean
}

export interface ShareDialogProps {
  api: ApiClient
  request: OpenRequest
  onClose: () => void
  onSaved: (result: SavedResult) => void
  onDeclinesSeen: () => void
}

function fmtDate(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleDateString(document.documentElement.lang || 'en', {
    day: 'numeric',
    month: 'short',
  })
}

export function ShareDialog({ api, request, onClose, onSaved, onDeclinesSeen }: ShareDialogProps) {
  const toast = useAppToast()
  const queryClient = useQueryClient()
  const type = request.resourceType
  const id = request.resourceId
  const groups = useQuery({
    queryKey: ['share-dialog', 'groups'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/sharing/groups')
      if (error || !data) throw new Error('groups')
      return data as ShareGroup[]
    },
    staleTime: 60_000,
  })
  const state = useQuery({
    queryKey: ['share-dialog', 'state', type, id],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/sharing/{resource_type}/{resource_id}', {
        params: { path: { resource_type: type, resource_id: id } },
      })
      if (error || !data) throw new Error('state')
      return data as ShareState
    },
    gcTime: 0,
  })

  const [model, setModel] = useState<Model | null>(null)
  useEffect(() => {
    if (groups.data && state.data && !model) setModel(newModel(request, groups.data, state.data))
  }, [groups.data, state.data, model, request])

  const [query, setQuery] = useState('')
  const [pickerKey, setPickerKey] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const [confirmBroad, setConfirmBroad] = useState<{ hint: string } | null>(null)
  const listRef = useRef<HTMLUListElement | null>(null)
  const focusAfter = useRef<string | null>(null)

  // The picker re-mounts to clear itself after a pick; keep the caller in it
  // so several groups can be added in a row.
  useEffect(() => {
    if (pickerKey > 0) document.getElementById('share-dialog-search')?.focus()
  }, [pickerKey])

  const rows = useMemo(() => (model ? buildRows(model, fmtDate) : []), [model])
  const summary = model ? changeSummary(model) : null
  const options = model ? availableGroups(model, query) : []

  useEffect(() => {
    const want = focusAfter.current
    if (want === null || !listRef.current) return
    focusAfter.current = null
    const el =
      listRef.current.querySelector<HTMLElement>(`[data-group-id="${CSS.escape(want)}"] button`) ??
      listRef.current.querySelector<HTMLElement>('button') ??
      document.getElementById('share-dialog-search')
    el?.focus()
  }, [rows])

  const requestClose = () => {
    if (busy) return
    if (summary?.dirty) setConfirmDiscard(true)
    else onClose()
  }

  const act = (a: Act, r: Row) => {
    if (!model) return
    if (a === 'dismiss') {
      void dismiss(r.id)
      return
    }
    focusAfter.current = r.id
    setModel(applyAct(model, a, r.id))
  }

  const dismiss = async (groupId: string) => {
    setError(null)
    const res = await api
      .POST('/api/sharing/{resource_type}/{resource_id}/declines/seen', {
        params: { path: { resource_type: type, resource_id: id } },
        body: { group_id: groupId },
      })
      .catch(() => null)
    if (!res?.response.ok) {
      setError("Couldn't dismiss that. Try again.")
      return
    }
    focusAfter.current = ''
    setModel((m) => (m ? { ...m, declined: m.declined.filter((d) => d.group_id !== groupId) } : m))
    void queryClient.invalidateQueries({ queryKey: ['notifications'] })
    onDeclinesSeen()
  }

  const save = async (confirmBroadShare = false) => {
    if (!model) return
    const ids = desiredGroupIds(model)
    // Artifacts: a level for every kept group above plain "read"; a removed
    // group carries none, so un-sharing also clears its level.
    const levels = model.artifact
      ? Object.fromEntries(
          ids
            .filter((g) => (model.levels[g] || 'read') !== 'read')
            .map((g) => [g, model.levels[g] ?? 'read']),
        )
      : undefined
    setBusy(true)
    setError(null)
    try {
      const {
        data: ok,
        error: failed,
        response: res,
      } = await api.PUT('/api/sharing/{resource_type}/{resource_id}', {
        params: { path: { resource_type: type, resource_id: id } },
        body: {
          group_ids: ids,
          confirm_broad_share: confirmBroadShare,
          ...(levels ? { levels } : {}),
        },
      })
      const data = (ok ?? failed ?? {}) as { detail?: unknown } & ShareState
      const detail = data.detail as { error?: string; hint?: string } | undefined
      // Data apps can ask for confirmation of a broad share (structured 409).
      if (
        type === 'data_app' &&
        res.status === 409 &&
        detail &&
        ['broad_share_needs_confirmation', 'recipient_missing_package_grant'].includes(
          detail.error ?? '',
        )
      ) {
        setConfirmBroad({ hint: detail.hint || 'Resend with confirmation to proceed anyway.' })
        return
      }
      if (!res.ok) {
        setError(
          model.agent
            ? friendlySaveError(res.status, data.detail)
            : "Sharing couldn't be saved. Try again.",
        )
        return
      }
      const added = model.added
      const removed = model.granted.filter((g) => model.removed[g])
      const withdrawn = model.pending.filter((g) => model.removed[g])
      const nameOf = (g: string) => groupName(model, g) || 'this group'
      toast(
        savedToast(request, res.status === 202, data, added, removed, withdrawn, nameOf),
        'success',
      )
      onSaved({ state: data, queued: res.status === 202 })
    } catch {
      setError("Sharing couldn't be saved. Try again.")
    } finally {
      setBusy(false)
    }
  }

  const loadFailed = groups.isError || state.isError
  const noGroups = groups.isSuccess && groups.data.length === 0
  const hasCount = model
    ? model.granted.filter((g) => !model.removed[g]).length + model.locked.length
    : 0
  const waiting = model ? model.pending.filter((g) => !model.removed[g]).length : 0
  const verb = request.resourceType === 'agent' ? 'use' : 'see'
  const lines = noteLines(request)

  return (
    <>
      <Modal open onOpenChange={(next) => !next && requestClose()}>
        <Modal.Content
          size="medium"
          className="share-dialog-react"
          onEscapeKeyDown={(e) => {
            // The Combobox closes its own list first; a dirty dialog asks.
            if (summary?.dirty) {
              e.preventDefault()
              requestClose()
            }
          }}
          onInteractOutside={(e) => {
            if (summary?.dirty) {
              e.preventDefault()
              requestClose()
            }
          }}
        >
          <Modal.Header
            description={<span title={request.title}>{request.title || 'this item'}</span>}
          >
            Share
          </Modal.Header>
          <Modal.Body inert={busy || undefined}>
            {loadFailed ? (
              <div className="tw:flex tw:items-center tw:gap-3 tw:py-2">
                <span className="tw:text-sm" style={{ color: C.textSecondary }}>
                  Sharing couldn't be loaded.
                </span>
                <Button
                  type="button"
                  size="small"
                  variant="outline"
                  onClick={() => {
                    void groups.refetch()
                    void state.refetch()
                  }}
                >
                  Try again
                </Button>
              </div>
            ) : noGroups ? (
              <p className="tw:m-0 tw:text-sm" style={{ color: C.textSecondary }}>
                You're not in any groups yet, so there's nobody to share with. Ask an admin to add
                you to a group.
              </p>
            ) : !model ? (
              <p className="tw:m-0 tw:text-sm" style={{ color: C.textMuted }}>
                Loading groups…
              </p>
            ) : (
              <div className="tw:flex tw:flex-col">
                {lines.length > 0 && (
                  <div
                    className="tw:flex tw:flex-col tw:gap-1.5 tw:rounded-lg tw:py-3 tw:text-sm"
                    style={{
                      background: C.sunken,
                      color: C.textSecondary,
                      marginBottom: 16,
                      paddingInline: 14,
                    }}
                  >
                    {lines.map((l) => (
                      <span key={l.text} style={l.warn ? { color: C.warnInk } : undefined}>
                        {l.text}
                      </span>
                    ))}
                  </div>
                )}
                <label
                  htmlFor="share-dialog-search"
                  className="tw:mb-1.5 tw:block tw:text-xs tw:font-semibold"
                  style={{ color: C.textSecondary }}
                >
                  Add a group
                </label>
                <Combobox<ShareGroup>
                  key={pickerKey}
                  id="share-dialog-search"
                  variant="primary"
                  prefix={<Search aria-hidden size={16} />}
                  placeholder="Search groups, or Everyone"
                  items={options}
                  value={null}
                  allowClear={false}
                  filter={null}
                  itemToStringLabel={(g) => (g.is_everyone ? 'Everyone' : g.name)}
                  isItemEqualToValue={(a, b) => a.id === b.id}
                  itemToIcon={() => <Users aria-hidden size={14} />}
                  itemToLabel={(g) =>
                    g.is_everyone ? (
                      <span className="tw:flex tw:flex-col">
                        <span>Everyone</span>
                        <span className="tw:text-xs" style={{ color: C.textMuted }}>
                          Every account, including people who join later
                        </span>
                      </span>
                    ) : (
                      g.name
                    )
                  }
                  empty={
                    query.trim()
                      ? `No group matches “${query.trim()}”.`
                      : 'Every group you can share with is already listed.'
                  }
                  onQueryChange={setQuery}
                  onValueChange={(g) => {
                    if (!g) return
                    setModel((m) => (m ? addGroup(m, g.id) : m))
                    setQuery('')
                    setPickerKey((k) => k + 1)
                  }}
                />
                {!request.isAdmin && (
                  <p className="tw:mb-0 tw:text-xs" style={{ color: C.textMuted, marginTop: 6 }}>
                    You can share with groups you're in. Need another team? Ask an admin.
                  </p>
                )}

                <div className="tw:mt-5 tw:mb-1 tw:flex tw:items-baseline tw:justify-between tw:gap-3">
                  <h3
                    className="tw:m-0 tw:text-xs tw:font-semibold"
                    style={{ color: C.textSecondary }}
                  >
                    Who can {verb} it
                  </h3>
                  {(hasCount > 0 || waiting > 0) && (
                    <span className="tw:text-xs" style={{ color: C.textMuted }}>
                      {plural(hasCount, 'group', 'groups')}
                      {waiting ? ` · ${waiting} waiting` : ''}
                    </span>
                  )}
                </div>

                <ul
                  ref={listRef}
                  className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0"
                >
                  {rows.length === 0 && !model.people && !model.audience && (
                    <li
                      className="tw:flex tw:flex-col tw:items-center tw:gap-1 tw:rounded-lg tw:px-4 tw:py-5 tw:text-center"
                      style={{ background: C.sunken }}
                    >
                      <strong className="tw:text-sm" style={{ color: C.text }}>
                        {model.agent ? 'Only you can use it' : 'Only you can see this'}
                      </strong>
                      <span className="tw:text-sm" style={{ color: C.textSecondary }}>
                        {model.approval
                          ? 'Add a group above. An admin reviews each new group before its members can use it.'
                          : 'Add a group above to share it.'}
                      </span>
                    </li>
                  )}
                  {rows.map((r) => (
                    <ShareRow
                      key={`${r.kind}:${r.id}`}
                      row={r}
                      onAct={(a) => act(a, r)}
                      onLevel={(level) => {
                        focusAfter.current = null
                        setModel((m) => (m ? { ...m, levels: { ...m.levels, [r.id]: level } } : m))
                      }}
                    />
                  ))}
                </ul>
              </div>
            )}
            {error && (
              <p
                role="alert"
                className="tw:mt-3 tw:mb-0 tw:rounded-lg tw:px-3 tw:py-2 tw:text-sm"
                style={{
                  background: 'var(--ds-accent-danger-bg)',
                  color: 'var(--ds-accent-danger-ink)',
                }}
              >
                {error}
              </p>
            )}
          </Modal.Body>
          <Modal.Footer className="tw:flex-wrap">
            <span
              aria-live="polite"
              className="tw:mr-auto tw:min-w-0 tw:text-xs"
              style={{ color: C.textSecondary, flex: '1 1 200px' }}
            >
              {summary?.text ?? ''}
            </span>
            <Button type="button" variant="outline" onClick={requestClose} disabled={busy}>
              Cancel
            </Button>
            <Button
              type="button"
              variant="primary"
              disabled={!summary?.dirty || busy}
              onClick={() => void save()}
            >
              {busy ? 'Saving…' : (summary?.saveLabel ?? 'Save')}
            </Button>
          </Modal.Footer>
        </Modal.Content>
      </Modal>

      <AlertModal
        open={confirmDiscard}
        onOpenChange={setConfirmDiscard}
        onConfirm={() => {
          setConfirmDiscard(false)
          onClose()
        }}
      >
        <AlertModal.Content
          variant="danger"
          title="Discard your changes?"
          confirmLabel="Discard"
          cancelLabel="Keep editing"
        >
          Nothing is saved yet. If you close now, the changes you made here are lost.
        </AlertModal.Content>
      </AlertModal>

      <AlertModal
        open={!!confirmBroad}
        onOpenChange={(next) => !next && setConfirmBroad(null)}
        onConfirm={() => {
          setConfirmBroad(null)
          void save(true)
        }}
      >
        <AlertModal.Content
          variant="danger"
          title="This share needs confirmation"
          confirmLabel="Share anyway"
          cancelLabel="Cancel"
        >
          {confirmBroad?.hint}
        </AlertModal.Content>
      </AlertModal>
    </>
  )
}

function ShareRow({
  row: r,
  onAct,
  onLevel,
}: {
  row: Row
  onAct: (a: Act) => void
  onLevel: (level: string) => void
}) {
  const tile = TILE[r.tone]
  return (
    <li
      data-group-id={r.id}
      className="tw:grid tw:items-start tw:gap-x-3 tw:py-2.5"
      style={{ gridTemplateColumns: '32px minmax(0, 1fr) auto', rowGap: 6 }}
    >
      <span
        aria-hidden
        className="tw:flex tw:size-8 tw:items-center tw:justify-center tw:rounded-lg"
        style={tile}
      >
        {r.kind === 'locked' ? <Lock size={16} /> : <Users size={16} />}
      </span>
      <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
        <span
          className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-2 tw:gap-y-1"
          style={{ minHeight: 22 }}
        >
          <span
            className="tw:text-sm tw:font-semibold"
            style={{
              color: r.removing ? C.textMuted : C.text,
              textDecoration: r.removing ? 'line-through' : undefined,
              overflowWrap: 'anywhere',
            }}
          >
            {r.name}
          </span>
          {!(r.level && r.kind === 'granted') && (
            <Badge variant="pill" color={BADGE[r.tone]}>
              {r.status}
            </Badge>
          )}
        </span>
        {r.meta && (
          <span className="tw:text-xs" style={{ color: C.textSecondary }}>
            {r.meta}
          </span>
        )}
        {!r.quote && r.noReason && (
          <span className="tw:text-xs" style={{ color: C.textSecondary }}>
            No reason given.
          </span>
        )}
      </span>
      <span className="tw:flex tw:min-h-8 tw:items-center tw:gap-1">
        {r.level && (
          <Select
            aria-label={`Access for ${r.name}`}
            sizing="small"
            items={LEVELS.map(([value, label]) => ({ value, label }))}
            value={r.level}
            onValueChange={(v) => v && onLevel(v)}
          />
        )}
        {r.actions.map((a) => (
          <Button
            key={a.act}
            type="button"
            size="small"
            variant={a.quiet ? 'invisible' : 'outline'}
            aria-label={`${a.label} ${r.name}`}
            onClick={() => onAct(a.act)}
          >
            {a.label}
          </Button>
        ))}
      </span>
      {r.quote && (
        <blockquote
          className="tw:m-0 tw:rounded-lg tw:px-2.5 tw:py-2 tw:text-sm"
          style={{
            gridColumn: '2 / -1',
            background: C.sunken,
            color: C.text,
            whiteSpace: 'pre-wrap',
            overflowWrap: 'anywhere',
          }}
        >
          {r.quote}
        </blockquote>
      )}
    </li>
  )
}
