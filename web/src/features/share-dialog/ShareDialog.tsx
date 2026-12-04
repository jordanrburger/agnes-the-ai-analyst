import { Alert, AlertModal, Badge, Button, Combobox, Modal, Select } from '@keboola/design'
import { settingsHref } from '../agents-list/model'
import { Calendar, Link as LinkIcon, Lock, Search, User, Users, XIcon } from '@keboola/design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
} from 'react'
import type { ApiClient } from '../../api/client'
import { agentsListApi } from '../agents-list/api'
import { toast } from '../../patterns/toast'
import { copyText, copyTitledLink } from '../../patterns/useCopy'
import { copiedLinkMessage, currentInstanceName, linkVersionHint } from './copiedLink'
import { dialogOpener, useDiscardGuard } from '../../patterns/DialogShell'
import { IconButton, Note, PersonAvatar } from '../../patterns'
import {
  addGroup,
  addPerson,
  applyAct,
  audienceCount,
  savedAudience,
  type ShareOwner,
  availableGroups,
  sharedGroupNames,
  buildRows,
  changeSummary,
  clearedDeclines,
  endChangeOf,
  endKey,
  everyPerson,
  isEveryoneId,
  groupName,
  needsMarkReady,
  needsSharingSave,
  newModel,
  noteLines,
  notReadyToPublish,
  withArrivals,
  removePerson,
  savedToast,
  setGroupEnds,
  setPersonEnds,
  setPersonLevel,
  RELOAD_FAILED,
  SAVE_UNCONFIRMED,
  sharingSaveError,
  type Act,
  type Model,
  type OpenRequest,
  type Row,
  type ShareGroup,
  type SharePerson,
  type ShareState,
  type Tone,
} from './model'
import {
  checkBody,
  CHECKING,
  leftOutOf,
  leftOutText,
  outcomeLine,
  allowedText,
  partialToast,
  personOutcomes,
  savePreview,
  saveRefusal,
  shareBody,
  waitingForData,
  withoutSkipped,
  type LeftOut,
  type OutcomeLine,
  type PersonOutcome,
} from './outcome'
import { AllowDataNote, BlockedNote, CheckFailedNote, LeftOutNote } from './OutcomeNotes'
import { postShareCheck, useShareCheck } from './useShareCheck'
import { StateView } from '../../patterns/StateView'
import { StatusMark } from '../../patterns/StatusMark'
import type { StatusTone } from '../../patterns/statusWords'
import { formatTimestamp } from '../../patterns/timeFormat'
import { pluralWord } from '../../patterns/pluralize'
import { AccessEndField } from '../artifact-detail/AccessEndField'
import { addPersonProblem } from '../artifact-detail/access'
import { endSavedText, hasEnded } from '../artifact-detail/accessEnds'
import type { PersonMatch } from '../artifact-detail/api'
import { PeopleRows } from '../artifact-detail/PeopleGrants'
import { AllowData, type AllowTarget, type DataApprovalWrite } from '../data-approvals/AllowData'
import { RevokeApproval, type RevokeTarget } from '../data-approvals/RevokeApproval'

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
  leftOut?: boolean
}

export interface ExtraSave {
  check: () => boolean
  save: () => Promise<boolean>
}

export interface PeopleEditor {
  people: SharePerson[]
  add: (person: SharePerson) => void
  setLevel: (id: string, level: string) => void
  setEnds: (id: string, endsAt: string | null) => void
  remove: (id: string) => void
  registerSave: (key: string, entry: ExtraSave | null) => void
  dirty: boolean
}

export interface LeadControls {
  begin: () => void
  end: (changed: boolean) => Promise<void>
}

export const LEAD_SAVING = 'Wait a moment, an access request is still being saved.'

export interface ShareDialogProps {
  api: ApiClient
  request: OpenRequest
  onClose: () => void
  onSaved: (result: SavedResult) => void
  onDeclinesSeen: () => void
  onMarkedReady?: () => void
  extra?: ReactNode | ((people: PeopleEditor) => ReactNode)
  extraDirty?: boolean
  lead?: ReactNode | ((controls: LeadControls) => ReactNode)
  draftNote?: string
  findPeople?: (term: string) => Promise<PersonMatch[]>
  owner?: ShareOwner
  ownership?: ShareOwnership
}

type SharePick =
  | { kind: 'group'; group: ShareGroup }
  | { kind: 'person'; person: PersonMatch; has: boolean }
  | { kind: 'hint'; text: string }

interface PickGroup {
  label: string
  items: SharePick[]
}

export interface ShareOwnership {
  offeredTo: string | null
  offeredName?: string
  cancelling?: boolean
  onCancel?: () => void
  onMakeOwner?: (person: SharePerson) => void
}

const MIN_PERSON_QUERY = 2

export function ShareDialog({
  api,
  request,
  onClose,
  onSaved,
  onDeclinesSeen,
  onMarkedReady,
  extra,
  extraDirty = false,
  lead,
  draftNote,
  findPeople,
  owner,
  ownership,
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
  useEffect(() => {
    if (groups.data && state.data && !model) setModel(newModel(request, groups.data, state.data))
  }, [groups.data, state.data, model, request])
  const [leadHolds, setLeadHolds] = useState(0)
  const [mergeNeeded, setMergeNeeded] = useState(0)
  const [merged, setMerged] = useState(0)
  useEffect(() => {
    if (!state.data) return
    setModel((current) => (current ? withArrivals(current, state.data) : current))
    setMerged(state.dataUpdatedAt)
  }, [state.data, state.dataUpdatedAt])
  const refetchState = state.refetch
  const leadControls = useMemo<LeadControls>(
    () => ({
      begin: () => setLeadHolds((n) => n + 1),
      end: async (changed) => {
        if (changed) {
          const result = await refetchState()
          setMergeNeeded((at) => Math.max(at, result.dataUpdatedAt))
        }
        setLeadHolds((n) => Math.max(0, n - 1))
      },
    }),
    [refetchState],
  )
  const leadSaving = leadHolds > 0 || merged < mergeNeeded

  const wanted = useMemo(() => (model?.artifact ? checkBody(model) : null), [model])
  const check = useShareCheck({
    id,
    body: wanted,
    revision: model?.generation ?? null,
    post: (artifactId, body) => postShareCheck(api, artifactId, body),
  })
  const recheck = check.retry
  const [leftOut, setLeftOut] = useState<LeftOut[]>([])
  useEffect(() => {
    if (!model) return
    const touched = (key: string) => {
      const now = model.people.find((p) => p.id === key)
      const before = model.peopleAtOpen.find((p) => p.id === key)
      return Boolean(now) && (now?.level !== before?.level || now?.endsAt !== before?.endsAt)
    }
    setLeftOut((current) =>
      current.some((p) => touched(p.key)) ? current.filter((p) => !touched(p.key)) : current,
    )
  }, [model])

  const [query, setQuery] = useState('')
  const [dating, setDating] = useState<string | null>(null)
  const [personProblem, setPersonProblem] = useState<string | null>(null)
  const typed = query.trim()
  const [term, setTerm] = useState('')
  useEffect(() => {
    const timer = window.setTimeout(() => setTerm(typed), 250)
    return () => window.clearTimeout(timer)
  }, [typed])
  const personMatches = useQuery({
    queryKey: ['artifact-detail', 'people-search', term],
    queryFn: () => (findPeople ? findPeople(term) : Promise.resolve([])),
    enabled: Boolean(findPeople) && term.length >= MIN_PERSON_QUERY,
  })
  const [pickerKey, setPickerKey] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const [savedAll, setSavedAll] = useState(false)
  const [confirmBroad, setConfirmBroad] = useState<{ hint: string } | null>(null)
  const [allowing, setAllowing] = useState<AllowTarget | null>(null)
  const [revoking, setRevoking] = useState<RevokeTarget | null>(null)
  const deciding = allowing !== null || revoking !== null
  const [readied, setReadied] = useState(false)
  const [notReady, setNotReady] = useState(false)
  const listRef = useRef<HTMLUListElement | null>(null)
  const focusAfter = useRef<string | null>(null)
  const opener = useRef<HTMLElement | null>(null)
  const extraSaves = useRef(new Map<string, ExtraSave>())
  const registerSave = useCallback((key: string, entry: ExtraSave | null) => {
    if (entry) extraSaves.current.set(key, entry)
    else extraSaves.current.delete(key)
  }, [])
  const checkExtras = () =>
    [...extraSaves.current.values()].map((entry) => entry.check()).every(Boolean)
  const saveExtras = async () => {
    for (const entry of extraSaves.current.values()) {
      if (!(await entry.save())) return false
    }
    return true
  }

  useEffect(() => {
    if (pickerKey > 0) document.getElementById('share-dialog-search')?.focus()
  }, [pickerKey])

  const linkReach = useMemo(
    () => ({
      instanceName: request.instanceName || currentInstanceName(),
      publicLinks: request.publicLinks ?? false,
      password: Boolean(request.linkPassword),
      owner: request.linkOwner,
      collaborators: request.linkCollaborators,
    }),
    [
      request.instanceName,
      request.publicLinks,
      request.linkPassword,
      request.linkCollaborators,
      request.linkOwner,
    ],
  )
  const hasExtra = Boolean(extra)
  const rows = useMemo(
    () =>
      model
        ? buildRows(hasExtra ? { ...model, people: [], audience: null } : model, (iso) =>
            formatTimestamp(iso),
          )
        : [],
    [model, hasExtra],
  )
  const summary = model ? changeSummary(model) : null
  const dirty = Boolean(summary?.dirty) || extraDirty
  const unsaved = dirty || Boolean(draftNote)
  useDiscardGuard({ open: true, dirty: unsaved })
  const left = model && check.fresh ? leftOutText(check.data) : ''
  const effective = model && left ? changeSummary(withoutSkipped(model, check.data)) : summary
  const refusal = model?.artifact
    ? saveRefusal(check, { changes: Boolean(effective?.dirty) || extraDirty })
    : undefined
  const refused = Boolean(refusal && check.data?.refused)
  const summaryText = savePreview({
    refused,
    changes: Boolean(effective?.dirty),
    text: effective?.text ?? '',
    left,
  })
  const footerText = summary?.dirty
    ? extraDirty && !refused
      ? `${summaryText} Link changes save too.`
      : summaryText
    : extraDirty
      ? 'Changes not saved yet.'
      : draftNote
        ? draftNote
        : savedAll
          ? 'All changes saved.'
          : ''
  const options = model ? availableGroups(model, query) : []
  const sharedNames = sharedGroupNames(model?.groups ?? [])
  const groupLabel = (g: ShareGroup) =>
    g.is_everyone ? (
      <span className="tw:flex tw:flex-col">
        <span>Everyone</span>
        <span className="tw:text-xs" style={{ color: C.textMuted }}>
          Every account, including people who join later
        </span>
      </span>
    ) : g.key && g.key !== g.name && sharedNames.has(g.name.toLowerCase()) ? (
      <span className="tw:flex tw:flex-col">
        <span>{g.name}</span>
        <span className="tw:text-xs" style={{ color: C.textMuted }}>
          {g.key}
        </span>
      </span>
    ) : (
      g.name
    )
  const groupPicks: SharePick[] = options.map((group) => ({ kind: 'group', group }))
  const personPicks: SharePick[] =
    typed.length < MIN_PERSON_QUERY
      ? [{ kind: 'hint', text: 'Keep typing a name or email to find people' }]
      : personMatches.isFetching || term !== typed
        ? [{ kind: 'hint', text: 'Searching people…' }]
        : personMatches.isError
          ? [
              {
                kind: 'hint',
                text: personMatches.error.message.includes('429')
                  ? 'Too many searches, try again in a minute.'
                  : "Couldn't search people. Try again.",
              },
            ]
          : (personMatches.data ?? []).map((person) => ({
              kind: 'person',
              person,
              has: (model?.people ?? []).some((p) => p.id === person.user_id),
            }))
  const pickGroups: PickGroup[] = findPeople
    ? [
        { label: 'Groups', items: groupPicks },
        { label: 'People', items: personPicks },
      ].filter((g) => g.items.length > 0)
    : []
  const pickEmpty = `No one matches “${typed}”. Try their email.`
  const addPick = (pick: SharePick | null) => {
    if (!pick || !model || pick.kind === 'hint') return
    if (pick.kind === 'group') {
      setModel((m) => (m ? addGroup(m, pick.group.id) : m))
    } else {
      const refused = addPersonProblem(model.people, pick.person.email)
      if (refused) {
        setPersonProblem(refused)
        return
      }
      setModel((m) =>
        m
          ? addPerson(m, {
              id: pick.person.user_id,
              email: pick.person.email,
              name: pick.person.name || pick.person.email,
              level: 'read',
            })
          : m,
      )
    }
    setPersonProblem(null)
    setQuery('')
    setPickerKey((k) => k + 1)
  }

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
    if (unsaved) setConfirmDiscard(true)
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

  const reload = async (): Promise<boolean> => {
    const result = await refetchState()
    if (!result.data || result.isError) return false
    const saved = result.data
    setModel((current) => (current ? withArrivals(current, saved) : current))
    recheck()
    return true
  }

  const save = async (confirmBroadShare = false, approval?: DataApprovalWrite) => {
    if (!model || leadSaving || (refusal && !approval)) return
    if (!checkExtras()) return
    const hadExtras = extraDirty
    if (!approval && !needsSharingSave(model)) {
      setBusy(true)
      setError(null)
      const cleared = clearedDeclines(model).length
      const ok = (await saveExtras()) && (await clearDeclines(model))
      if (model.artifact && hadExtras) await reload()
      setBusy(false)
      if (!ok) return
      setSavedAll(true)
      if (hadExtras && state.data) onSaved({ state: state.data, queued: false })
      toast(
        cleared
          ? pluralWord(cleared, 'Decline cleared.', 'Declines cleared.')
          : 'Sharing settings saved.',
        'success',
      )
      if (!extra) onClose()
      return
    }
    setBusy(true)
    setError(null)
    setNotReady(false)
    setLeftOut([])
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
          ...shareBody(model),
          confirm_broad_share: confirmBroadShare,
          ...(model.artifact ? { skip_uncovered: true } : {}),
          ...(approval ? { ...approval, users: everyPerson(model) } : {}),
          ...(model.artifact && model.generation !== null
            ? { expected_share_generation: model.generation }
            : {}),
        },
      })
      const data = (ok ?? failed ?? {}) as {
        detail?: unknown
        outcomes?: PersonOutcome[] | null
      } & ShareState
      const detail = data.detail as { error?: string; hint?: string; message?: string } | undefined
      if (
        type === 'data_app' &&
        res.status === 409 &&
        detail &&
        [
          'broad_share_needs_confirmation',
          'recipient_missing_package_grant',
          'service_app_share_needs_confirmation',
        ].includes(detail.error ?? '')
      ) {
        setConfirmBroad({
          hint: detail.message || detail.hint || 'Resend with confirmation to proceed anyway.',
        })
        return
      }
      if (!res.ok) {
        await undoReady()
        if (res.status === 409 && data.detail === 'share_changed_since' && !(await reload())) {
          setError(RELOAD_FAILED)
          return
        }
        if (approval) recheck()
        setError(sharingSaveError(res.status, data.detail, model.agent))
        return
      }
      const added = model.added
      const removed = model.granted.filter((g) => model.removed[g])
      const withdrawn = model.pending.filter((g) => model.removed[g])
      const nameOf = (g: string) => groupName(model, g) || 'this group'
      const endChange = endChangeOf(model)
      const left = leftOutOf(
        data.outcomes,
        (userId) => model.people.find((p) => p.id === userId)?.name ?? 'A person',
      )
      const unchanged =
        left.length > 0 && model.generation !== null && data.share_generation === model.generation
      const extrasSaved = await saveExtras()
      if (!extrasSaved) {
        toast(
          "Access saved, but the link settings weren't. See the message in the dialog.",
          'error',
        )
      } else if (left.length > 0) {
        toast(
          approval
            ? `${allowedText(approval.approve_data.length)} ${partialToast(left, true)}`
            : partialToast(left, !unchanged || hadExtras),
          'warning',
        )
      } else if (approval) {
        toast(allowedText(approval.approve_data.length), 'success')
        setSavedAll(true)
      } else {
        toast(
          extra
            ? res.status === 202
              ? 'Group share requested.'
              : endChange && !hadExtras
                ? endSavedText(endChange.name, endChange.endsAt)
                : hadExtras
                  ? 'Sharing settings saved.'
                  : 'Access saved.'
            : savedToast(request, res.status === 202, data, added, removed, withdrawn, nameOf),
          'success',
        )
        setSavedAll(true)
      }
      if (left.length > 0) setSavedAll(false)
      if (!(await clearDeclines(model))) {
        toast("Shared, but the decline wasn't cleared. Open Share to clear it.", 'error')
      }
      setModel((current) => {
        if (!current) return current
        const saved = newModel(request, current.groups, data)
        return { ...saved, declined: current.declined, cleared: current.cleared }
      })
      setLeftOut(left)
      if (left.length === 0 || !unchanged || hadExtras)
        onSaved({ state: data, queued: res.status === 202, leftOut: left.length > 0 })
      if (model.artifact && (hadExtras || approval)) await reload()
    } catch {
      await undoReady()
      if (model.artifact) setError((await reload()) ? SAVE_UNCONFIRMED : RELOAD_FAILED)
      else setError("Sharing couldn't be saved. Try again.")
    } finally {
      setBusy(false)
    }
  }

  const loadFailed = groups.isError || state.isError
  const noGroups = groups.isSuccess && groups.data.length === 0
  const count = model ? audienceCount(model) : ''
  const verb = model?.agent ? 'use' : 'see'
  const lines = noteLines({ ...request, draft: request.draft && !readied })
  const datable = (r: Row) =>
    Boolean(model?.artifact) &&
    !r.removing &&
    (r.kind === 'granted' || r.kind === 'added') &&
    !(model && isEveryoneId(model, r.id) && model.audience === 'everyone')
  const outcomeOf = personOutcomes(check.data)
  const personLine = (personId: string): OutcomeLine | null => {
    const isNew = !model?.peopleAtOpen.some((p) => p.id === personId)
    const person = model?.people.find((p) => p.id === personId)
    const outcome = person ? outcomeOf(person) : undefined
    if (outcome) {
      const line = outcomeLine(outcome, isNew)
      const held = state.data?.users?.find((u) => u.user_id === personId)?.data_approval
      if (!line || !person || !outcome.approved_by || !held || !check.data?.data_tables) return line
      return {
        ...line,
        action: {
          label: 'Revoke data…',
          description: `Revoke the data approval of ${person.name}`,
          onClick: () =>
            setRevoking({
              id: held.id,
              person: person.name,
              artifact: request.title ? `“${request.title}”` : 'this artifact',
            }),
        },
      }
    }
    return isNew && check.checking && check.data?.shared_data
      ? { text: CHECKING, attention: false }
      : null
  }
  const waiting =
    check.fresh && model?.editPeople
      ? waitingForData(
          check.data,
          (personId) => !hasEnded(model?.people.find((p) => p.id === personId)?.endsAt),
        )
      : null
  const allowTarget = (): AllowTarget | null =>
    waiting && {
      people: waiting.ids.map((personId) => ({
        id: personId,
        name: model?.people.find((p) => p.id === personId)?.name ?? 'A person',
        isNew: !model?.peopleAtOpen.some((p) => p.id === personId),
      })),
      tables: waiting.tables.tables,
      fingerprint: waiting.tables.fingerprint,
    }
  const notesStyle =
    leftOut.length > 0 || waiting || check.failed || (check.data?.blockers ?? []).length > 0
      ? { marginBottom: 16 }
      : undefined
  const editor: PeopleEditor = {
    people: model?.people ?? [],
    add: (person) => setModel((m) => (m ? addPerson(m, person) : m)),
    setLevel: (personId, level) => setModel((m) => (m ? setPersonLevel(m, personId, level) : m)),
    setEnds: (personId, endsAt) => setModel((m) => (m ? setPersonEnds(m, personId, endsAt) : m)),
    remove: (personId) => setModel((m) => (m ? removePerson(m, personId) : m)),
    registerSave,
    dirty,
  }

  return (
    <>
      <Modal open onOpenChange={(next) => !next && !deciding && requestClose()}>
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
            if (deciding) e.preventDefault()
            else if (unsaved) {
              e.preventDefault()
              requestClose()
            }
          }}
          onInteractOutside={(e) => {
            if (deciding) e.preventDefault()
            else if (unsaved) {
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
                  Groups couldn't be loaded.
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
            ) : !model ? (
              <StateView state="loading" message="Loading groups…" />
            ) : (
              <div className="tw:flex tw:flex-col">
                {typeof lead === 'function' ? lead(leadControls) : lead}
                {lines.length > 0 && (
                  <div className="tw:flex tw:flex-col tw:gap-2 tw:mb-4">
                    {lines.map((l) => (
                      <Alert key={l.text} variant={l.warn ? 'warning' : 'info'}>
                        {l.text}
                      </Alert>
                    ))}
                  </div>
                )}
                <div className="tw:flex tw:flex-col tw:gap-2" style={notesStyle}>
                  <LeftOutNote
                    people={leftOut}
                    onDismiss={(key) =>
                      setLeftOut((current) => current.filter((p) => p.key !== key))
                    }
                  />
                  <BlockedNote check={check} linkPending={extraDirty} />
                  <CheckFailedNote check={check} />
                  <AllowDataNote
                    count={waiting?.ids.length ?? 0}
                    onAllow={() => setAllowing(allowTarget())}
                  />
                </div>
                {(findPeople || !noGroups) && (
                  <label
                    htmlFor="share-dialog-search"
                    className="tw:mb-1.5 tw:block tw:text-xs tw:font-semibold"
                    style={{ color: C.textSecondary }}
                  >
                    {findPeople ? 'Add people or groups' : 'Add a group'}
                  </label>
                )}
                {findPeople ? (
                  <>
                    <Combobox<SharePick, PickGroup>
                      key={pickerKey}
                      id="share-dialog-search"
                      prefix={<Search aria-hidden size={16} />}
                      placeholder="Name, email or group"
                      items={pickGroups}
                      groupToLabel={(g) => g.label}
                      itemToDisabled={(p) => p.kind === 'hint' || (p.kind === 'person' && p.has)}
                      value={null}
                      allowClear={false}
                      filter={null}
                      itemToStringLabel={pickText}
                      isItemEqualToValue={(a, b) => pickKey(a) === pickKey(b)}
                      itemToIcon={(p) =>
                        p.kind === 'group' ? (
                          <Users aria-hidden size={14} />
                        ) : p.kind === 'person' ? (
                          <User aria-hidden size={14} />
                        ) : null
                      }
                      itemToLabel={(p) =>
                        p.kind === 'group' ? (
                          groupLabel(p.group)
                        ) : p.kind === 'hint' ? (
                          <span style={{ color: C.textMuted }}>{p.text}</span>
                        ) : (
                          <span className="tw:flex tw:flex-col">
                            <span>
                              {p.person.name || p.person.email}
                              {p.has ? ' · Has access' : ''}
                            </span>
                            {p.person.name && (
                              <span className="tw:text-xs" style={{ color: C.textMuted }}>
                                {p.person.email}
                              </span>
                            )}
                          </span>
                        )
                      }
                      empty={pickEmpty}
                      onQueryChange={setQuery}
                      onValueChange={addPick}
                    />
                    {personProblem && (
                      <div className="tw:mt-2">
                        <Note tone="danger" role="alert">
                          {personProblem}
                        </Note>
                      </div>
                    )}
                  </>
                ) : noGroups ? (
                  <p className="tw:m-0 tw:text-sm" style={{ color: C.textSecondary }}>
                    No groups are available to add. Ask an admin to add you to a group.
                  </p>
                ) : (
                  <>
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
                      itemToLabel={groupLabel}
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
                      <p
                        className="tw:mb-0 tw:text-xs"
                        style={{ color: C.textMuted, marginTop: 6 }}
                      >
                        You can share with groups you're in. Need another team? Ask an admin.
                      </p>
                    )}
                  </>
                )}

                <div className="tw:mt-5 tw:mb-1 tw:flex tw:items-baseline tw:justify-between tw:gap-3">
                  <h3
                    className="tw:m-0 tw:text-xs tw:font-semibold"
                    style={{ color: C.textSecondary }}
                  >
                    {findPeople
                      ? 'Who has access'
                      : extra
                        ? 'Groups with access'
                        : `Who can ${verb} it`}
                  </h3>
                  {count && !findPeople && (
                    <span className="tw:text-xs" style={{ color: C.textMuted }}>
                      {count}
                    </span>
                  )}
                </div>

                <ul
                  ref={listRef}
                  className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0"
                >
                  {findPeople && owner && (
                    <li
                      className="tw:grid tw:items-center tw:gap-x-3 tw:py-2.5"
                      style={{ gridTemplateColumns: '32px minmax(0, 1fr) auto' }}
                    >
                      <PersonAvatar user={{ name: owner.name }} size={32} aria-hidden />
                      <span className="tw:flex tw:min-w-0 tw:flex-col">
                        <span
                          className="tw:truncate tw:text-sm tw:font-semibold"
                          title={owner.name}
                        >
                          {owner.name}
                          {owner.you ? ' (you)' : ''}
                        </span>
                        {ownership?.offeredTo &&
                          !model.people.some((p) => p.id === ownership.offeredTo) && (
                            <span
                              className="tw:flex tw:items-center tw:gap-1 tw:text-xs"
                              style={{ color: C.textSecondary }}
                            >
                              Ownership offered to {ownership.offeredName || 'someone'}
                              {ownership.onCancel && (
                                <>
                                  {' · '}
                                  <Button
                                    type="button"
                                    variant="invisible"
                                    size="small"
                                    disabled={ownership.cancelling}
                                    aria-label="Cancel the ownership offer"
                                    onClick={ownership.onCancel}
                                  >
                                    {ownership.cancelling ? 'Cancelling…' : 'Cancel'}
                                  </Button>
                                </>
                              )}
                            </span>
                          )}
                      </span>
                      <span className="tw:pr-2 tw:text-sm" style={{ color: C.textSecondary }}>
                        Owner
                      </span>
                    </li>
                  )}
                  {rows.length === 0 &&
                    hasExtra &&
                    !(findPeople && (owner || model.people.length > 0)) && (
                      <li className="tw:py-1 tw:text-sm" style={{ color: C.textMuted }}>
                        {findPeople ? 'No one added yet.' : 'Not shared with any group yet.'}
                      </li>
                    )}
                  {rows.length === 0 &&
                    !hasExtra &&
                    !(model.editPeople && model.people.length > 0) && (
                      <li
                        className="tw:flex tw:flex-col tw:items-center tw:gap-1 tw:rounded-lg tw:px-4 tw:py-5 tw:text-center"
                        style={{ background: C.sunken }}
                      >
                        <strong className="tw:text-sm" style={{ color: C.text }}>
                          {extra
                            ? 'Not shared with any group yet'
                            : model.agent
                              ? 'Only you can use it'
                              : 'Only you can see this'}
                        </strong>
                        {!noGroups && (
                          <span className="tw:text-sm" style={{ color: C.textSecondary }}>
                            {model.approval
                              ? 'Add a group above. An admin reviews each new group before its members can use it.'
                              : 'Add a group above to share it.'}
                          </span>
                        )}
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
                      unified={Boolean(findPeople)}
                      endLabel={
                        findPeople && datable(r) && !model.groupEnds[endKey(model, r.id)]
                          ? 'Add end date'
                          : undefined
                      }
                      endOpen={dating === r.id}
                      onEnd={() => setDating(dating === r.id ? null : r.id)}
                      end={
                        datable(r) &&
                        (!findPeople || model.groupEnds[endKey(model, r.id)] || dating === r.id) ? (
                          <AccessEndField
                            target={r.name}
                            endsAt={model.groupEnds[endKey(model, r.id)] ?? null}
                            {...(findPeople
                              ? {
                                  open: dating === r.id,
                                  onOpenChange: (open: boolean) => setDating(open ? r.id : null),
                                }
                              : {})}
                            onChange={(endsAt) =>
                              setModel((m) => (m ? setGroupEnds(m, r.id, endsAt) : m))
                            }
                          />
                        ) : undefined
                      }
                    />
                  ))}
                </ul>
                {findPeople && (
                  <PeopleRows
                    editor={editor}
                    dating={dating}
                    onDating={setDating}
                    isNew={(personId) => !model.peopleAtOpen.some((p) => p.id === personId)}
                    ownership={ownership}
                    outcome={personLine}
                  />
                )}
                {typeof extra === 'function' ? extra(editor) : extra}
              </div>
            )}
            {notReady && (
              <div className="tw:mt-3">
                <Alert variant="warning">
                  <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-2">
                    <span>
                      {`Say what “${request.title || 'this agent'}” is for in its panel before you share it.`}
                    </span>
                    <Button
                      type="button"
                      variant="secondary"
                      size="small"
                      onClick={() => window.location.assign(settingsHref({ id }))}
                    >
                      Open the agent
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
            {request.linkUrl && request.linkVersion && (
              <p className="tw:m-0 tw:basis-full tw:text-sm tw:text-muted-foreground">
                {linkVersionHint(request.linkVersion)}
              </p>
            )}
            {request.linkUrl && (
              <Button
                type="button"
                variant="secondary"
                disabled={!model}
                disabledReason={
                  model
                    ? undefined
                    : loadFailed
                      ? 'Sharing could not be loaded.'
                      : 'Sharing is still loading.'
                }
                onClick={() => {
                  if (!model) return
                  const copied = copiedLinkMessage(savedAudience(model, linkReach), unsaved)
                  void (request.linkTitle === undefined
                    ? copyText(request.linkUrl ?? '', { copied })
                    : copyTitledLink(request.linkUrl ?? '', request.linkTitle, { copied }))
                }}
              >
                <LinkIcon aria-hidden size={16} />
                Copy link
              </Button>
            )}
            {request.linkUrl && request.linkVersion?.url && (
              <Button
                type="button"
                variant="invisible"
                disabled={!model}
                disabledReason={
                  model
                    ? undefined
                    : loadFailed
                      ? 'Sharing could not be loaded.'
                      : 'Sharing is still loading.'
                }
                onClick={() => {
                  const pinned = request.linkVersion
                  if (!model || !pinned?.url) return
                  const copied = copiedLinkMessage(
                    savedAudience(model, linkReach),
                    unsaved,
                    `Link to v${pinned.showing} copied.`,
                  )
                  void (request.linkTitle === undefined
                    ? copyText(pinned.url, { copied })
                    : copyTitledLink(pinned.url, `${request.linkTitle} (v${pinned.showing})`, {
                        copied,
                      }))
                }}
              >
                {`Copy link to v${request.linkVersion.showing}`}
              </Button>
            )}
            <span
              aria-live="polite"
              className="tw:mr-auto tw:min-w-0 tw:text-xs"
              style={{ color: C.textSecondary, flex: '1 1 160px' }}
            >
              {footerText}
            </span>
            <span className="tw:ml-auto tw:flex tw:shrink-0 tw:items-center tw:gap-2">
              {dirty ? (
                <>
                  <Button type="button" variant="invisible" onClick={requestClose} disabled={busy}>
                    Cancel
                  </Button>
                  <Button
                    type="button"
                    variant="primary"
                    disabled={busy || leadSaving}
                    disabledReason={leadSaving ? LEAD_SAVING : refusal}
                    onClick={() => void save()}
                  >
                    {busy ? 'Saving…' : (summary?.saveLabel ?? 'Save')}
                  </Button>
                </>
              ) : (
                <Button type="button" variant="primary" onClick={requestClose} disabled={busy}>
                  Done
                </Button>
              )}
            </span>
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
          Unsaved changes will be lost. Changes already saved will be kept.
        </AlertModal.Content>
      </AlertModal>

      {allowing && (
        <AllowData
          target={allowing}
          busy={busy}
          otherChanges={dirty}
          onClose={() => setAllowing(null)}
          onAllow={(write) => void save(false, write).finally(() => setAllowing(null))}
        />
      )}
      <RevokeApproval
        api={api}
        target={revoking}
        onClose={() => setRevoking(null)}
        onRevoked={() => void reload()}
      />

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
  unified = false,
  endLabel,
  endOpen = false,
  onEnd,
  end,
}: {
  row: Row
  levelOptions: readonly (readonly [string, string])[]
  onAct: (a: Act) => void
  onLevel: (level: string) => void
  unified?: boolean
  endLabel?: string
  endOpen?: boolean
  onEnd?: () => void
  end?: ReactNode
}) {
  const tile = TILE[r.tone]
  const state = rowState(r)
  return (
    <li
      data-group-id={r.id}
      className={`share-row tw:grid tw:gap-x-3 tw:py-2.5 ${unified ? 'tw:items-center' : 'tw:items-start'}`}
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
        {endLabel && onEnd && (
          <Button
            type="button"
            variant="invisible"
            size="small"
            aria-label={`Add an access end date for ${r.name}`}
            aria-expanded={endOpen}
            onClick={onEnd}
          >
            <Calendar aria-hidden size={14} />
            {endLabel}
          </Button>
        )}
        {r.level && (
          <Select
            aria-label={unified ? `Role for ${r.name}` : `Access for ${r.name}`}
            items={levelOptions.map(([value, label]) => ({ value, label }))}
            value={r.level}
            onValueChange={(v) => v && onLevel(v)}
          />
        )}
        {r.actions.map((a) =>
          a.label === 'Remove' ? (
            <span key={a.act} className="share-row__remove">
              <IconButton
                label={`Remove ${r.name}`}
                variant="invisible"
                size="icon-sm"
                onClick={() => onAct(a.act)}
              >
                <XIcon aria-hidden size={16} />
              </IconButton>
            </span>
          ) : (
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
          ),
        )}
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
      {end && (
        <div className="tw:text-sm" style={{ gridColumn: '2 / -1' }}>
          {end}
        </div>
      )}
    </li>
  )
}

function pickKey(p: SharePick): string {
  return p.kind === 'group'
    ? `g:${p.group.id}`
    : p.kind === 'person'
      ? `p:${p.person.user_id}`
      : `h:${p.text}`
}

function pickText(p: SharePick): string {
  if (p.kind === 'group') return p.group.is_everyone ? 'Everyone' : p.group.name
  if (p.kind === 'person') return `${p.person.name || p.person.email} <${p.person.email}>`
  return p.text
}
