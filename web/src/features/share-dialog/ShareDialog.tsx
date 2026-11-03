import { Alert, AlertModal, Badge, Button, Combobox, Modal, Select } from '@keboola/design'
import { Lock, Search, Users } from '@keboola/design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type ComponentProps, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { agentsListApi } from '../agents-list/api'
import { toast } from '../../patterns/toast'
import { dialogOpener } from '../../patterns/DialogShell'
import {
  addGroup,
  addPerson,
  applyAct,
  audienceCount,
  availableGroups,
  buildRows,
  changeSummary,
  clearedDeclines,
  desiredGroupIds,
  friendlySaveError,
  groupName,
  groupsDirty,
  needsMarkReady,
  needsSharingSave,
  newModel,
  noteLines,
  notReadyToPublish,
  peopleBody,
  peopleSaveError,
  removePerson,
  savedToast,
  setPersonLevel,
  type Act,
  type Model,
  type OpenRequest,
  type Row,
  type ShareGroup,
  type SharePerson,
  type ShareState,
  type Tone,
} from './model'
import { StateView } from '../../patterns/StateView'
import { CopyValue } from '../../patterns/CopyValue'
import {
  AccessPicker,
  LinkSection,
  OpenedBy,
  PersonRows,
  useGroupAudiences,
  withAudience,
} from './ArtifactAccess'
import {
  addPerson as addPersonHit,
  peopleChanged,
  missingEmail,
  peopleOf,
  reachOf,
  reachWrites,
  type Person,
  type Reach,
} from './artifactReach'
import { StatusMark } from '../../patterns/StatusMark'
import type { StatusTone } from '../../patterns/statusWords'
import { formatTimestamp } from '../../patterns/timeFormat'
import { pluralWord } from '../../patterns/pluralize'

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
function rowState(r: Row): StatusTone | null {
  if (r.removing) return null
  if (r.kind === 'pending') return 'draft'
  if (r.kind === 'declined') return 'stopped'
  return null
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

export interface PeopleEditor {
  people: SharePerson[]
  add: (person: SharePerson) => void
  setLevel: (id: string, level: string) => void
  remove: (id: string) => void
}

export interface ShareDialogProps {
  api: ApiClient
  request: OpenRequest
  onClose: () => void
  onSaved: (result: SavedResult) => void
  onDeclinesSeen: () => void
  onMarkedReady?: () => void
  extra?: ReactNode | ((people: PeopleEditor) => ReactNode)
  extraDirty?: boolean
}

export function ShareDialog({
  api,
  request,
  onClose,
  onSaved,
  onDeclinesSeen,
  onMarkedReady,
  extra,
  extraDirty = false,
}: ShareDialogProps) {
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
    staleTime: 0,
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
  const artifactMode = type === 'artifact' && !request.editPeople
  const [peopleAtOpen, setPeopleAtOpen] = useState<Person[]>([])
  const [people, setPeople] = useState<Person[]>([])
  const [reachAtOpen, setReachAtOpen] = useState<Reach>('groups')
  const [reach, setReach] = useState<Reach>('groups')
  useEffect(() => {
    if (!groups.data || !state.data || model) return
    const next = newModel(request, groups.data, state.data)
    if (artifactMode) {
      const listed = peopleOf(state.data)
      setPeopleAtOpen(listed)
      setPeople(listed)
      const r = reachOf(state.data)
      setReachAtOpen(r)
      setReach(r)
      setModel({ ...next, people: [], audience: null })
    } else setModel(next)
  }, [groups.data, state.data, model, request, artifactMode])
  const peopleDirty = artifactMode && peopleChanged(peopleAtOpen, people)
  const reachDirty = artifactMode && reach !== reachAtOpen

  const [query, setQuery] = useState('')
  const [pickerKey, setPickerKey] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const [confirmBroad, setConfirmBroad] = useState<{ hint: string } | null>(null)
  const [readied, setReadied] = useState(false)
  const [notReady, setNotReady] = useState(false)
  const listRef = useRef<HTMLUListElement | null>(null)
  const focusAfter = useRef<string | null>(null)
  const opener = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (pickerKey > 0) document.getElementById('share-dialog-search')?.focus()
  }, [pickerKey])

  const audiences = useGroupAudiences(api, id, artifactMode)
  const rows = useMemo(
    () =>
      model
        ? buildRows(model, (iso) => formatTimestamp(iso)).map((r) => withAudience(r, audiences))
        : [],
    [model, audiences],
  )
  const reachable = artifactMode && (people.length > 0 || reach !== 'groups')
  const rawSummary = model ? changeSummary(model) : null
  const groupSummary =
    rawSummary && reachable
      ? { ...rawSummary, text: rawSummary.text.replace(/ Only you will see it\.$/, '') }
      : rawSummary
  const extraParts = [
    peopleDirty ? 'changes who has access directly' : null,
    reachDirty ? 'changes who can open the link' : null,
  ].filter(Boolean)
  const summary = groupSummary
    ? groupSummary.dirty || !extraParts.length
      ? extraParts.length
        ? {
            ...groupSummary,
            text: `${groupSummary.text.replace(/\.$/, '')}, and ${extraParts.join(' and ')}.`,
          }
        : groupSummary
      : { text: `Saving ${extraParts.join(' and ')}.`, dirty: true, saveLabel: 'Save' }
    : null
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
    if (summary?.dirty || extraDirty) setConfirmDiscard(true)
    else onClose()
  }

  const act = (a: Act, r: Row) => {
    if (!model) return
    focusAfter.current = r.id
    setModel(applyAct(model, a, r.id))
  }

  const clearDeclines = async (current: Model): Promise<boolean> => {
    const clearing = clearedDeclines(current)
    if (!clearing.length) return true
    const done = new Set<string>()
    for (const groupId of clearing) {
      const res = await api
        .POST('/api/sharing/{resource_type}/{resource_id}/declines/seen', {
          params: { path: { resource_type: type, resource_id: id } },
          body: { group_id: groupId },
        })
        .catch(() => null)
      if (!res?.response.ok) break
      done.add(groupId)
    }
    if (done.size) {
      setModel((m) => {
        if (!m) return m
        const cleared = { ...m.cleared }
        for (const g of done) delete cleared[g]
        return { ...m, cleared, declined: m.declined.filter((d) => !done.has(d.group_id)) }
      })
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      onDeclinesSeen()
    }
    if (done.size < clearing.length) {
      setError("Couldn't clear the decline. Try again.")
      return false
    }
    return true
  }

  const saveReach = async (): Promise<boolean> => {
    for (const write of reachWrites(reachAtOpen, reach)) {
      const res =
        write.path === 'audience'
          ? await api
              .PATCH('/api/artifacts/{artifact_id}', {
                params: { path: { artifact_id: id } },
                body: write.body,
              } as never)
              .catch(() => null)
          : await api
              .PUT('/api/artifacts/{artifact_id}/visibility', {
                params: { path: { artifact_id: id } },
                body: write.body,
              } as never)
              .catch(() => null)
      if (!res?.response.ok) {
        setError("Who can open the link couldn't be changed. Try again.")
        return false
      }
    }
    setReachAtOpen(reach)
    return true
  }

  const save = async (confirmBroadShare = false) => {
    if (!model) return
    if (peopleDirty && missingEmail(people)) {
      setError(
        "Someone listed here has no email on file, so direct access can't be changed from here. Ask an admin.",
      )
      return
    }
    if (!needsSharingSave(model) && !peopleDirty && reachDirty) {
      setBusy(true)
      setError(null)
      const ok = await saveReach()
      setBusy(false)
      if (!ok) return
      toast('Sharing updated', 'success')
      onSaved({ state: state.data ?? {}, queued: false })
      return
    }
    if (!needsSharingSave(model) && !peopleDirty) {
      setBusy(true)
      setError(null)
      const cleared = clearedDeclines(model).length
      const ok = await clearDeclines(model)
      setBusy(false)
      if (!ok) return
      toast(pluralWord(cleared, 'Decline cleared.', 'Declines cleared.'), 'success')
      onClose()
      return
    }
    const ids = desiredGroupIds(model)
    const users = model.editPeople ? peopleBody(model) : null
    const sendGroups = !users || groupsDirty(model)
    const levels =
      model.levelOptions.length > 0
        ? Object.fromEntries(
            ids
              .filter((g) => (model.levels[g] || 'read') !== 'read')
              .map((g) => [g, model.levels[g] ?? 'read']),
          )
        : undefined
    setBusy(true)
    setError(null)
    setNotReady(false)
    let justReadied = false
    const undoReady = async () => {
      if (!justReadied) return
      await api
        .PUT('/api/v1/agents/{agent_id}', {
          params: { path: { agent_id: id } },
          body: { status: 'draft' },
        })
        .catch(() => null)
      setReadied(false)
    }
    if (!readied && needsMarkReady(request, model)) {
      try {
        await agentsListApi(api).markReady(id)
      } catch (e) {
        if (notReadyToPublish(e)) setNotReady(true)
        else setError('Could not mark the agent ready: ' + (e instanceof Error ? e.message : ''))
        setBusy(false)
        return
      }
      justReadied = true
      setReadied(true)
      onMarkedReady?.()
    }
    try {
      const {
        data: ok,
        error: failed,
        response: res,
      } = await api.PUT('/api/sharing/{resource_type}/{resource_id}', {
        params: { path: { resource_type: type, resource_id: id } },
        body: {
          ...(sendGroups ? { group_ids: ids } : {}),
          confirm_broad_share: confirmBroadShare,
          ...(sendGroups && levels ? { levels } : {}),
          ...(users ? { users } : {}),
          ...(peopleDirty
            ? { users: people.map((p) => ({ email: p.email, level: p.level })) }
            : {}),
        },
      })
      const data = (ok ?? failed ?? {}) as { detail?: unknown } & ShareState
      const detail = data.detail as { error?: string; hint?: string } | undefined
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
        await undoReady()
        setError(
          model.agent
            ? friendlySaveError(res.status, data.detail)
            : (peopleSaveError(data.detail) ?? "Sharing couldn't be saved. Try again."),
        )
        return
      }
      if (reachDirty && !(await saveReach())) {
        setPeopleAtOpen(people)
        setModel((m) =>
          m
            ? {
                ...m,
                granted: desiredGroupIds(m),
                pending: [],
                added: [],
                removed: {},
                levelsAtOpen: { ...m.levels },
              }
            : m,
        )
        setError("Groups and people were saved, but who can open the link wasn't. Try again.")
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
      if (!(await clearDeclines(model))) {
        toast("Shared, but the decline wasn't cleared. Open Share to clear it.", 'error')
      }
      onSaved({ state: data, queued: res.status === 202 })
    } catch {
      await undoReady()
      setError("Sharing couldn't be saved. Try again.")
    } finally {
      setBusy(false)
    }
  }

  const loadFailed = groups.isError || state.isError
  const noGroups = groups.isSuccess && groups.data.length === 0
  const count = model ? audienceCount(model) : ''
  const verb = model?.agent ? 'use' : 'see'
  const lines = noteLines({ ...request, draft: request.draft && !readied })
  const editor: PeopleEditor = {
    people: model?.people ?? [],
    add: (person) => setModel((m) => (m ? addPerson(m, person) : m)),
    setLevel: (personId, level) => setModel((m) => (m ? setPersonLevel(m, personId, level) : m)),
    remove: (personId) => setModel((m) => (m ? removePerson(m, personId) : m)),
  }

  return (
    <>
      <Modal open onOpenChange={(next) => !next && requestClose()}>
        <Modal.Content
          size="medium"
          className="share-dialog-react"
          onOpenAutoFocus={() => {
            opener.current = dialogOpener()
          }}
          onCloseAutoFocus={(e) => {
            if (opener.current?.isConnected) {
              e.preventDefault()
              opener.current.focus()
            }
            opener.current = null
          }}
          onEscapeKeyDown={(e) => {
            if (summary?.dirty || extraDirty) {
              e.preventDefault()
              requestClose()
            }
          }}
          onInteractOutside={(e) => {
            if (summary?.dirty || extraDirty) {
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
                  variant="secondary"
                  onClick={() => {
                    void groups.refetch()
                    void state.refetch()
                  }}
                >
                  Try again
                </Button>
              </div>
            ) : noGroups && !artifactMode ? (
              <p className="tw:m-0 tw:text-sm" style={{ color: C.textSecondary }}>
                You're not in any groups yet, so there's nobody to share with. Ask an admin to add
                you to a group.
              </p>
            ) : !model ? (
              <StateView state="loading" message="Loading groups…" />
            ) : (
              <div className="tw:flex tw:flex-col">
                {lines.length > 0 && (
                  <div className="tw:flex tw:flex-col tw:gap-2" style={{ marginBottom: 16 }}>
                    {lines.map((l) => (
                      <Alert key={l.text} variant={l.warn ? 'warning' : 'info'}>
                        {l.text}
                      </Alert>
                    ))}
                  </div>
                )}
                {artifactMode ? (
                  <AccessPicker
                    api={api}
                    people={people}
                    groups={options}
                    query={query}
                    onQueryChange={setQuery}
                    onPickGroup={(g) => setModel((m) => (m ? addGroup(m, g.id) : m))}
                    onPickPerson={(hit) => setPeople((list) => addPersonHit(list, hit))}
                  />
                ) : (
                  <>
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
                  </>
                )}
                {!request.isAdmin && (
                  <p className="tw:mb-0 tw:text-xs" style={{ color: C.textMuted, marginTop: 6 }}>
                    {artifactMode
                      ? "You can add anyone by name, and groups you're in. Need another team? Ask an admin."
                      : "You can share with groups you're in. Need another team? Ask an admin."}
                  </p>
                )}

                <div className="tw:mt-5 tw:mb-1 tw:flex tw:items-baseline tw:justify-between tw:gap-3">
                  <h3
                    className="tw:m-0 tw:text-xs tw:font-semibold"
                    style={{ color: C.textSecondary }}
                  >
                    {artifactMode ? 'Who has access' : `Who can ${verb} it`}
                  </h3>
                  {count && (
                    <span className="tw:text-xs" style={{ color: C.textMuted }}>
                      {count}
                    </span>
                  )}
                </div>

                <ul
                  ref={listRef}
                  className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0"
                >
                  {rows.length === 0 &&
                    !(model.editPeople && model.people.length > 0) &&
                    !(artifactMode && (people.length > 0 || reach !== 'groups')) && (
                      <li
                        className="tw:flex tw:flex-col tw:items-center tw:gap-1 tw:rounded-lg tw:px-4 tw:py-5 tw:text-center"
                        style={{ background: C.sunken }}
                      >
                        <strong className="tw:text-sm" style={{ color: C.text }}>
                          {model.agent ? 'Only you can use it' : 'Only you can see this'}
                        </strong>
                        <span className="tw:text-sm" style={{ color: C.textSecondary }}>
                          {model.approval
                            ? `Add ${artifactMode ? 'people or a group' : 'a group'} above. An admin reviews each new group before its members can use it.`
                            : `Add ${artifactMode ? 'people or a group' : 'a group'} above to share it.`}
                        </span>
                      </li>
                    )}
                  {rows.map((r) => (
                    <ShareRow
                      key={`${r.kind}:${r.id}`}
                      row={r}
                      levelOptions={model.levelOptions}
                      onAct={(a) => act(a, r)}
                      onLevel={(level) => {
                        focusAfter.current = null
                        setModel((m) => (m ? { ...m, levels: { ...m.levels, [r.id]: level } } : m))
                      }}
                    />
                  ))}
                  {artifactMode && <PersonRows people={people} onChange={setPeople} />}
                </ul>
                {artifactMode && (
                  <LinkSection
                    reach={reach}
                    onChange={setReach}
                    instance={request.instanceName}
                    publicLinks={!!request.publicLinks}
                    linkUrl={request.linkUrl}
                  />
                )}
                {!artifactMode && request.linkUrl && (
                  <div className="tw:mt-5">
                    <CopyValue label="Link" value={request.linkUrl} />
                  </div>
                )}
                {artifactMode && <OpenedBy api={api} artifactId={id} />}
                {typeof extra === 'function' ? extra(editor) : extra}
              </div>
            )}
            {notReady && (
              <div className="tw:mt-3">
                <Alert variant="warning">
                  <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-2">
                    <span>
                      Give “{request.title || 'this agent'}” a role in the builder before you share
                      it.
                    </span>
                    <Button
                      type="button"
                      variant="secondary"
                      size="small"
                      onClick={() =>
                        window.location.assign(`/agents/build?open=${encodeURIComponent(id)}`)
                      }
                    >
                      Open builder
                    </Button>
                  </span>
                </Alert>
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
            <Button type="button" variant="invisible" onClick={requestClose} disabled={busy}>
              Cancel
            </Button>
            <Button
              type="button"
              variant="primary"
              disabled={busy}
              disabledReason={summary?.dirty ? undefined : 'Nothing to save yet.'}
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
  levelOptions,
  onAct,
  onLevel,
}: {
  row: Row
  levelOptions: readonly (readonly [string, string])[]
  onAct: (a: Act) => void
  onLevel: (level: string) => void
}) {
  const tile = TILE[r.tone]
  const state = rowState(r)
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
          {state ? (
            <StatusMark tone={state} label={r.status} />
          ) : (
            !(r.level && r.kind === 'granted') && (
              <Badge variant="pill" color={BADGE[r.tone]}>
                {r.status}
              </Badge>
            )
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
            items={levelOptions.map(([value, label]) => ({ value, label }))}
            value={r.level}
            onValueChange={(v) => v && onLevel(v)}
          />
        )}
        {r.actions.map((a) => (
          <Button
            key={a.act}
            type="button"
            size="small"
            variant={a.quiet ? 'invisible' : 'secondary'}
            aria-label={
              a.act === 'dismiss' ? `Got it, keep ${r.name} declined` : `${a.label} ${r.name}`
            }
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
