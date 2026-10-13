import {
  Button,
  ButtonInline,
  Combobox,
  FormGroup,
  Label,
  PasswordInput,
  Select,
  type SelectItem,
} from '@keboola/design'
import { Globe, Lock, User, Users, X } from '@keboola/design/icons'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import { toast } from '../../patterns/toast'
import { ConfirmAction, StateView } from '../../patterns'
import { T } from './styles'
import type { ArtifactRowData } from './types'
import {
  KEYS,
  type FiltersApi,
  type PersonMatch,
  type ShareGroup,
  type ShareLevel,
  type ShareState,
  type SharesUpdate,
} from './api'
import { isMine, ownerName, publicLinksOn } from './columns'

export type Reach = 'shared' | 'everyone' | 'public'

export const LEVEL_LABELS: Record<ShareLevel, string> = {
  read: 'Reader',
  contribute: 'Commenter',
  manage: 'Editor',
}

export function levelItems(commentsOpen: boolean): SelectItem[] {
  return [
    { value: 'read', label: 'Reader', hint: commentsOpen ? 'Opens and comments' : 'Opens it' },
    {
      value: 'contribute',
      label: 'Commenter',
      hint: commentsOpen ? 'Same as Reader while everyone can comment' : 'Opens and comments',
    },
    { value: 'manage', label: 'Editor', hint: 'Also changes it and its settings' },
  ]
}

const REACH_ITEMS: SelectItem[] = [
  { value: 'shared', label: 'Only the people and groups below' },
  { value: 'everyone', label: 'Everyone signed in' },
  { value: 'public', label: 'Anyone with the link' },
]

export function reachItems(publicOn: boolean): SelectItem[] {
  return publicOn ? REACH_ITEMS : REACH_ITEMS.filter((item) => item.value !== 'public')
}

const REACH_HELP: Record<Reach, string> = {
  shared: 'Nobody else can open it, even with the link.',
  everyone: 'Anyone who signs in here can open it with the link.',
  public: 'Anyone with the link can open it without signing in.',
}

const PUBLIC_OFF_HELP =
  'Public links are turned off on this instance. Only signed-in people can open it, as set below.'

export function reachHelp(reach: Reach, publicOn: boolean): string {
  return reach === 'public' && !publicOn ? PUBLIC_OFF_HELP : REACH_HELP[reach]
}

const REACH_DONE: Record<Reach, string> = {
  shared: 'Only the people and groups below can open it now',
  everyone: 'Everyone signed in can open it now',
  public: 'Anyone with the link can open it now',
}

export function rolesNote(reach: Reach, commentsOpen: boolean, publicOn = true): string | null {
  if (reach === 'shared' || (reach === 'public' && !publicOn)) return null
  const who = reach === 'public' ? 'Anyone with the link' : 'Everyone signed in'
  return commentsOpen
    ? `${who} can already open it and comment. Add someone here only to make them an editor.`
    : `${who} can already open it. Add someone here to let them comment or edit.`
}

export function reachOf(row: ArtifactRowData): Reach {
  if (row.visibility === 'public') return 'public'
  return row.instance_audience === 'everyone' ? 'everyone' : 'shared'
}

function asLevel(value: string | undefined): ShareLevel {
  return value === 'contribute' || value === 'manage' ? value : 'read'
}

export interface GroupGrant {
  id: string
  level: ShareLevel
}

export function groupGrants(state: ShareState): GroupGrant[] {
  const levels = state.levels ?? {}
  const ids = [...new Set([...(state.group_ids ?? []), ...Object.keys(levels)])]
  return ids.map((id) => ({ id, level: asLevel(levels[id]) }))
}

export function groupsUpdate(
  grants: readonly GroupGrant[],
  shareable: ReadonlySet<string>,
): SharesUpdate {
  const own = grants.filter((g) => shareable.has(g.id))
  return {
    group_ids: own.map((g) => g.id),
    levels: Object.fromEntries(own.filter((g) => g.level !== 'read').map((g) => [g.id, g.level])),
  }
}

export type ShareChange =
  | { kind: 'add-person'; email: string; level?: ShareLevel }
  | { kind: 'person-level'; email: string; level: ShareLevel }
  | { kind: 'remove-person'; email: string }
  | { kind: 'add-group'; id: string; level?: ShareLevel }
  | { kind: 'group-level'; id: string; level: ShareLevel }
  | { kind: 'remove-group'; id: string }

export function peopleOf(state: ShareState): { email: string; level: ShareLevel }[] | null {
  const users = state.users ?? []
  if (users.some((u) => !u.email)) return null
  return users.map((u) => ({ email: u.email ?? '', level: asLevel(u.level) }))
}

export function shareUpdate(
  state: ShareState,
  change: ShareChange,
  shareable: ReadonlySet<string>,
): SharesUpdate {
  if (
    change.kind === 'add-group' ||
    change.kind === 'group-level' ||
    change.kind === 'remove-group'
  ) {
    const grants = groupGrants(state)
    if (change.kind === 'remove-group')
      return shareable.has(change.id)
        ? groupsUpdate(
            grants.filter((g) => g.id !== change.id),
            shareable,
          )
        : { remove_group_ids: [change.id] }
    if (change.kind === 'add-group')
      return groupsUpdate(
        grants.some((g) => g.id === change.id)
          ? grants
          : [...grants, { id: change.id, level: change.level ?? 'read' }],
        shareable,
      )
    return groupsUpdate(
      grants.map((g) => (g.id === change.id ? { ...g, level: change.level } : g)),
      shareable,
    )
  }
  const people = peopleOf(state)
  if (!people) throw new Error('people_unavailable')
  if (change.kind === 'add-person')
    return {
      users: people.some((p) => p.email === change.email)
        ? people
        : [...people, { email: change.email, level: change.level ?? 'read' }],
    }
  if (change.kind === 'remove-person')
    return { users: people.filter((p) => p.email !== change.email) }
  return {
    users: people.map((p) => (p.email === change.email ? { ...p, level: change.level } : p)),
  }
}

export type ReachCall = { audience: 'everyone' | 'shared' } | { visibility: 'public' | 'instance' }

export function reachCalls(from: Reach, to: Reach): ReachCall[] {
  if (from === to) return []
  const calls: ReachCall[] = []
  if (to !== 'public') calls.push({ audience: to === 'everyone' ? 'everyone' : 'shared' })
  if (to === 'public' || from === 'public')
    calls.push({ visibility: to === 'public' ? 'public' : 'instance' })
  return calls
}

function sentence(value: string): string {
  const trimmed = value.trim()
  const capital = trimmed.charAt(0).toUpperCase() + trimmed.slice(1)
  return /[.!?]$/.test(capital) ? capital : `${capital}.`
}

const SHARE_ERRORS: Record<string, string> = {
  group_not_shareable:
    'You can only share with groups you belong to. Ask an admin to share it with that group.',
  rate_limited: 'Too many searches at once. Wait a moment and try again.',
  artifact_trashed: 'It is in the trash. Restore it before changing who has access.',
  resource_not_found: 'Only the owner or an admin can change who has access.',
  people_unavailable: 'People with access cannot be changed here. Use the full settings page.',
  audience_exceeded:
    'The account that fetches its live data cannot serve everyone you chose. Remove some of them, or switch live data to each reader’s own access on the full settings page.',
}

function names(list: unknown): string[] {
  if (!Array.isArray(list)) return []
  return list
    .map((item) =>
      item && typeof item === 'object' ? (item as Record<string, unknown>).name : undefined,
    )
    .filter((name): name is string => typeof name === 'string' && name.trim() !== '')
}

export function audienceGap(detail: Record<string, unknown>): string {
  const who = [...names(detail.uncovered_groups), ...names(detail.uncovered_people)]
  const count = Number(detail.uncovered_people_count ?? 0)
  if (!names(detail.uncovered_people).length && count > 0)
    who.push(count === 1 ? '1 person shared with directly' : `${count} people shared with directly`)
  if (detail.owner_uncovered === true) who.push('the owner')
  if (who.length <= 1) return who.join('')
  return `${who.slice(0, -1).join(', ')} and ${who[who.length - 1]}`
}

export function shareErrorText(error: unknown): string {
  const message = error instanceof Error ? error.message : ''
  let detail: Record<string, unknown> | string = message
  if (message.startsWith('{')) {
    try {
      detail = JSON.parse(message) as Record<string, unknown>
    } catch {
      detail = message
    }
  }
  if (message.startsWith('[')) return 'That change was not accepted. Check it and try again.'
  const code = typeof detail === 'string' ? detail : String(detail.error ?? '')
  if (code === 'unknown_user') {
    const email = typeof detail === 'object' && typeof detail.email === 'string' ? detail.email : ''
    return email ? `There is no account for ${email}.` : 'There is no account for that person.'
  }
  if (code === 'audience_exceeded' && typeof detail === 'object') {
    const who = audienceGap(detail)
    if (who)
      return `The account that fetches its live data cannot serve ${who}. Remove them here, or switch live data to each reader’s own access on the full settings page.`
  }
  if (SHARE_ERRORS[code]) return SHARE_ERRORS[code]
  if (typeof detail === 'object') {
    const text = [detail.message, detail.hint]
      .filter((v): v is string => typeof v === 'string' && v.trim() !== '')
      .map(sentence)
      .join(' ')
    if (text) return text
  }
  if (error instanceof ApiError && error.status >= 500)
    return 'Sharing could not be saved. Try again.'
  return 'Sharing could not be saved.'
}

type Candidate =
  | { kind: 'group'; id: string; label: string }
  | { kind: 'person'; id: string; label: string; email: string }

interface CandidateGroup {
  label: string
  items: Candidate[]
}

function candidateKey(c: Candidate): string {
  return `${c.kind}:${c.id}`
}

function Line({
  icon,
  name,
  detail,
  end,
}: {
  icon: ReactNode
  name: ReactNode
  detail?: ReactNode
  end: ReactNode
}) {
  return (
    <li className="tw:flex tw:items-center tw:gap-2 tw:py-1.5">
      <span
        aria-hidden
        className="tw:flex tw:size-8 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-full"
        style={{ background: T.surfaceSunken, color: T.textSecondary }}
      >
        {icon}
      </span>
      <span className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col">
        <span className="tw:truncate tw:text-sm" style={{ color: T.text }}>
          {name}
        </span>
        {detail && (
          <span className="tw:truncate tw:text-xs" style={{ color: T.textMuted }}>
            {detail}
          </span>
        )}
      </span>
      <span className="tw:flex tw:shrink-0 tw:items-center tw:gap-1">{end}</span>
    </li>
  )
}

function LevelPicker({
  label,
  value,
  items,
  disabled,
  onChange,
}: {
  label: string
  value: ShareLevel
  items: SelectItem[]
  disabled: boolean
  onChange: (level: ShareLevel) => void
}) {
  return (
    <Select
      aria-label={label}
      sizing="small"
      variant="inline"
      items={items}
      value={value}
      disabled={disabled}
      onValueChange={(next) => onChange(asLevel(next))}
    />
  )
}

function RemoveButton({
  label,
  disabled,
  onClick,
}: {
  label: string
  disabled: boolean
  onClick: () => void
}) {
  return (
    <Button
      type="button"
      variant="invisible"
      size="small"
      aria-label={label}
      disabled={disabled}
      onClick={onClick}
    >
      <X aria-hidden size={14} />
    </Button>
  )
}

function SubHeading({ id, children }: { id: string; children: ReactNode }) {
  return (
    <h4
      id={id}
      className="tw:text-xs tw:font-semibold"
      style={{ color: T.textSecondary, margin: 0 }}
    >
      {children}
    </h4>
  )
}

function PasswordControl({
  row,
  active,
  busy,
  onSet,
  onClear,
}: {
  row: ArtifactRowData
  active: boolean
  busy: boolean
  onSet: (password: string) => void
  onClear: () => void
}) {
  const [editing, setEditing] = useState(false)
  const [password, setPassword] = useState('')
  if (editing)
    return (
      <form
        className="tw:flex tw:flex-col tw:gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          if (!password) return
          onSet(password)
          setPassword('')
          setEditing(false)
        }}
      >
        <Label htmlFor="share-password">New password</Label>
        <PasswordInput
          id="share-password"
          autoComplete="new-password"
          allowPasswordToggle
          autoFocus
          sizing="small"
          value={password}
          onValueChange={setPassword}
        />
        <span className="tw:flex tw:gap-2">
          <Button type="submit" variant="primary" size="small" disabled={!password || busy}>
            Save password
          </Button>
          <Button type="button" variant="invisible" size="small" onClick={() => setEditing(false)}>
            Cancel
          </Button>
        </span>
      </form>
    )
  return (
    <span className="tw:flex tw:items-center tw:justify-between tw:gap-2 tw:text-sm">
      <span className="tw:flex tw:items-center tw:gap-1.5" style={{ color: T.textSecondary }}>
        <Lock aria-hidden size={14} />
        {!active
          ? 'A password is kept for when the link is public'
          : row.has_password
            ? 'Asks for a password'
            : 'No password'}
      </span>
      <span className="tw:flex tw:items-center tw:gap-1">
        {active && (
          <Button
            type="button"
            variant="invisible"
            size="small"
            disabled={busy}
            onClick={() => setEditing(true)}
          >
            {row.has_password ? 'Change' : 'Add password'}
          </Button>
        )}
        {row.has_password && (
          <Button type="button" variant="invisible" size="small" disabled={busy} onClick={onClear}>
            Remove
          </Button>
        )}
      </span>
    </span>
  )
}

export function readerAccessText(
  row: ArtifactRowData,
  me: string | null,
  groups: readonly ShareGroup[],
): { access: string; change: string } {
  const verb = row.capabilities?.edit ? 'edit' : 'open'
  const viaIds = row.via_group_ids ?? []
  const everyoneIds = new Set(['everyone', ...groups.filter((g) => g.is_everyone).map((g) => g.id)])
  const names = new Map(groups.map((g) => [g.id, g.name]))
  const via = viaIds.flatMap((id) => {
    const name = everyoneIds.has(id) ? undefined : names.get(id)
    return name ? [name] : []
  })
  const reach = reachOf(row)
  const publicOn = publicLinksOn(row)
  const viaEveryone = viaIds.some((id) => everyoneIds.has(id))
  const reachesEveryone = reach === 'everyone' || (reach === 'public' && publicOn)
  const access = row.shared_directly
    ? `It was shared with you directly, so you can ${verb} it.`
    : via.length > 0
      ? `You can ${verb} it as a member of ${via.join(', ')}.`
      : reachesEveryone || viaEveryone
        ? `You can ${verb} it because everyone signed in here can.`
        : `You can ${verb} it.`
  const owner = isMine(row, me) ? 'you' : ownerName(row, me)
  return {
    access,
    change: `${reachHelp(reach, publicOn)} Only the owner, ${owner}, can change who has access.`,
  }
}

function useDebounced(value: string, delay: number): string {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return debounced
}

const SEARCH_DELAY_MS = 250

export function ArtifactSharing({
  api,
  row,
  me,
  onChanged,
  inlineUndo = false,
}: {
  api: FiltersApi
  row: ArtifactRowData
  me: string | null
  onChanged: () => void
  inlineUndo?: boolean
}) {
  const [lastChange, setLastChange] = useState<{ text: string; undo?: () => void } | null>(null)
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [pickerKey, setPickerKey] = useState(0)
  const [confirmPublic, setConfirmPublic] = useState(false)
  const [confirmRemove, setConfirmRemove] = useState<{ id: string; name: string } | null>(null)
  const [refocus, setRefocus] = useState(false)
  const pickerBox = useRef<HTMLDivElement | null>(null)
  const pickerId = useId()
  const trashed = row.status === 'trashed'
  const scope = { id: `artifact-sharing-${row.id}` }
  const shares = useQuery({ queryKey: KEYS.shares(row.id), queryFn: () => api.shares(row.id) })
  const groups = useQuery({
    queryKey: KEYS.shareGroups,
    queryFn: api.shareGroups,
    staleTime: 5 * 60_000,
  })
  const term = useDebounced(query.trim(), SEARCH_DELAY_MS)
  const people = useQuery({
    queryKey: KEYS.people(term),
    queryFn: () => api.searchPeople(term),
    enabled: term.length >= 2,
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
  const shareable = new Set((groups.data ?? []).map((g) => g.id))
  const save = useMutation({
    scope,
    mutationFn: async ({
      artifactId,
      change,
    }: {
      artifactId: string
      change: ShareChange
      done: string
      undo?: ShareChange
    }) => {
      await queryClient.cancelQueries({ queryKey: KEYS.shares(artifactId) })
      const current =
        queryClient.getQueryData<ShareState>(KEYS.shares(artifactId)) ??
        (await api.shares(artifactId))
      const next = await api.setShares(artifactId, shareUpdate(current, change, shareable))
      return { artifactId, next }
    },
    onMutate: () => setError(null),
    onSuccess: ({ artifactId, next }, { done, undo }) => {
      queryClient.setQueryData(KEYS.shares(artifactId), next)
      const revert = undo
        ? () => save.mutate({ artifactId, change: undo, done: 'Change undone' })
        : undefined
      setLastChange({ text: done, undo: revert })
      toast.success(done, {
        id: `artifact-sharing-${artifactId}`,
        action: revert ? { label: 'Undo', onClick: revert } : undefined,
      })
      onChanged()
    },
    onError: (e) => setError(shareErrorText(e)),
    onSettled: () => setRefocus(true),
  })
  useEffect(() => {
    if (!refocus || save.isPending) return
    const timer = window.setTimeout(() => {
      setRefocus(false)
      const active = document.activeElement
      if (active && active !== document.body && !pickerBox.current?.contains(active)) return
      pickerBox.current?.querySelector<HTMLInputElement>('input[role="combobox"]')?.focus()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [refocus, save.isPending])
  const link = useMutation({
    scope,
    mutationFn: async ({
      artifactId,
      action,
    }: {
      artifactId: string
      action: { from: Reach; to: Reach; undo?: boolean } | { password: string | null }
    }) => {
      if ('password' in action) {
        if (action.password === null) await api.clearPassword(artifactId)
        else await api.setPassword(artifactId, action.password)
        return
      }
      for (const call of reachCalls(action.from, action.to)) {
        if ('audience' in call) await api.setAudience(artifactId, call.audience)
        else await api.setVisibility(artifactId, call.visibility)
      }
    },
    onMutate: () => setError(null),
    onError: (e) => setError(shareErrorText(e)),
    onSuccess: (_d, { artifactId, action }) => {
      if (!('from' in action)) return
      if (action.undo) {
        setLastChange({ text: 'Change undone' })
        toast.success('Change undone', { id: `reach-undo-${artifactId}` })
        return
      }
      const revert = () =>
        action.from === 'public'
          ? setConfirmPublic(true)
          : link.mutate({
              artifactId,
              action: { from: action.to, to: action.from, undo: true },
            })
      setLastChange({ text: REACH_DONE[action.to], undo: revert })
      toast.success(REACH_DONE[action.to], {
        id: `reach-${artifactId}`,
        action: { label: 'Undo', onClick: revert },
      })
    },
    onSettled: () => onChanged(),
  })

  if (shares.isPending || groups.isPending)
    return <StateView state="loading" message="Loading who has access…" />
  if (shares.isError || !shares.data || groups.isError)
    return <StateView state="failed" message="Who has access could not be loaded." />

  const state = shares.data
  const known = new Map<string, ShareGroup>((groups.data ?? []).map((g) => [g.id, g]))
  const grants = groupGrants(state)
  const users = state.users ?? []
  const peopleEditable = peopleOf(state) !== null
  const busy = save.isPending || link.isPending || trashed
  const reach = reachOf(row)
  const publicOn = publicLinksOn(row)
  const commentsOpen = row.comments_open !== false
  const roles = levelItems(commentsOpen)
  const note = rolesNote(reach, commentsOpen, publicOn)
  const change = (c: ShareChange, done: string, undo?: ShareChange) =>
    save.mutate({ artifactId: row.id, change: c, done, undo })

  const taken = new Set([
    ...grants.map((g) => `group:${g.id}`),
    ...users.map((u) => `person:${u.user_id}`),
    ...(row.owner_user_id ? [`person:${row.owner_user_id}`] : []),
  ])
  const needle = query.trim().toLowerCase()
  const groupCandidates: Candidate[] = (groups.data ?? [])
    .filter((g) => !g.is_everyone && (!needle || g.name.toLowerCase().includes(needle)))
    .map((g) => ({ kind: 'group' as const, id: g.id, label: g.name }))
    .filter((c) => !taken.has(candidateKey(c)))
  const personCandidates: Candidate[] = (
    peopleEditable && term.length >= 2 ? (people.data?.data ?? []) : []
  )
    .map((p: PersonMatch) => ({
      kind: 'person' as const,
      id: p.user_id,
      label: p.name || p.email,
      email: p.email,
    }))
    .filter((c) => !taken.has(candidateKey(c)))
  const pickerItems: CandidateGroup[] = [
    ...(personCandidates.length ? [{ label: 'People', items: personCandidates }] : []),
    ...(groupCandidates.length ? [{ label: 'Groups', items: groupCandidates.slice(0, 8) }] : []),
  ]
  const pickerEmpty = people.isError
    ? shareErrorText(people.error)
    : query.trim().length < 2
      ? 'Type at least two letters of a name or email.'
      : people.isFetching || term !== query.trim()
        ? 'Searching…'
        : 'Nobody matches. People need to have signed in here once.'

  const add = (c: Candidate) => {
    setQuery('')
    setPickerKey((k) => k + 1)
    if (c.kind === 'person')
      change({ kind: 'add-person', email: c.email }, `Shared with ${c.label} as Reader`, {
        kind: 'remove-person',
        email: c.email,
      })
    else
      change({ kind: 'add-group', id: c.id }, `Shared with ${c.label} as Reader`, {
        kind: 'remove-group',
        id: c.id,
      })
  }

  const ownerLabel = isMine(row, me) ? 'You' : ownerName(row, me)
  const actingAsAdmin = !isMine(row, me)

  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      <section aria-labelledby="share-reach" className="tw:flex tw:flex-col tw:gap-2">
        <SubHeading id="share-reach">Who can open it</SubHeading>
        <Select
          aria-labelledby="share-reach"
          sizing="small"
          items={reachItems(publicOn)}
          value={reach === 'public' && !publicOn ? '' : reach}
          disabled={busy}
          onValueChange={(next) => {
            if (next === reach) return
            if (next === 'public') setConfirmPublic(true)
            else if (next === 'everyone' || next === 'shared')
              link.mutate({ artifactId: row.id, action: { from: reach, to: next } })
          }}
        />
        <span className="tw:text-xs" style={{ color: T.textMuted }}>
          {reachHelp(reach, publicOn)}
        </span>
        {actingAsAdmin && (
          <span className="tw:text-xs" style={{ color: T.textMuted }}>
            {ownerName(row, me)} owns it. You can change its access because you are an admin.
          </span>
        )}
        {(reach === 'public' || row.has_password) && (
          <PasswordControl
            row={row}
            active={reach === 'public'}
            busy={busy}
            onSet={(password) => link.mutate({ artifactId: row.id, action: { password } })}
            onClear={() => link.mutate({ artifactId: row.id, action: { password: null } })}
          />
        )}
      </section>

      <section aria-labelledby="share-people" className="tw:flex tw:flex-col tw:gap-2">
        <SubHeading id="share-people">People and groups</SubHeading>
        {note && (
          <span className="tw:text-xs" style={{ color: T.textMuted }}>
            {note}
          </span>
        )}
        <div ref={pickerBox}>
          {!trashed && (
            <Combobox<Candidate, CandidateGroup>
              key={pickerKey}
              id={pickerId}
              aria-labelledby="share-people"
              sizing="small"
              placeholder="Search people or groups to add"
              disabled={busy}
              items={pickerItems}
              value={null}
              allowClear={false}
              filter={null}
              itemToStringLabel={(c) => c.label}
              isItemEqualToValue={(a, b) => candidateKey(a) === candidateKey(b)}
              groupToLabel={(g) => g.label}
              itemToIcon={(c) =>
                c.kind === 'group' ? (
                  <Users aria-hidden size={14} />
                ) : (
                  <User aria-hidden size={14} />
                )
              }
              itemToLabel={(c) =>
                c.kind === 'person' && c.label !== c.email ? (
                  <span className="tw:flex tw:flex-col">
                    <span>{c.label}</span>
                    <span className="tw:text-xs" style={{ color: T.textMuted }}>
                      {c.email}
                    </span>
                  </span>
                ) : (
                  c.label
                )
              }
              empty={pickerEmpty}
              onQueryChange={setQuery}
              onValueChange={(c) => {
                if (c) add(c)
              }}
            />
          )}
        </div>
        {!peopleEditable && (
          <span className="tw:text-xs" style={{ color: T.textMuted }}>
            {SHARE_ERRORS.people_unavailable}
          </span>
        )}
        <ul className="tw:flex tw:flex-col" style={{ margin: 0, padding: 0, listStyle: 'none' }}>
          <Line
            icon={<User aria-hidden size={14} />}
            name={ownerLabel}
            detail={row.owner_email ?? undefined}
            end={
              <span className="tw:px-2 tw:text-sm" style={{ color: T.textMuted }}>
                Owner
              </span>
            }
          />
          {users.map((u) => {
            const name = u.name || u.email || 'Someone'
            const email = u.email ?? ''
            return (
              <Line
                key={`p-${u.user_id}`}
                icon={<User aria-hidden size={14} />}
                name={name}
                detail={u.name ? u.email : undefined}
                end={
                  <>
                    <LevelPicker
                      items={roles}
                      label={`Role for ${name}`}
                      value={asLevel(u.level)}
                      disabled={busy || !peopleEditable}
                      onChange={(level) =>
                        change(
                          { kind: 'person-level', email, level },
                          `${name} is now ${LEVEL_LABELS[level]}`,
                          { kind: 'person-level', email, level: asLevel(u.level) },
                        )
                      }
                    />
                    <RemoveButton
                      label={`Remove ${name}`}
                      disabled={busy || !peopleEditable}
                      onClick={() =>
                        change({ kind: 'remove-person', email }, `Removed ${name}`, {
                          kind: 'add-person',
                          email,
                          level: asLevel(u.level),
                        })
                      }
                    />
                  </>
                }
              />
            )
          })}
          {grants.map((g) => {
            const group = known.get(g.id)
            const everyone = group?.is_everyone === true || g.id === 'everyone'
            const name = everyone ? 'Everyone' : (group?.name ?? 'A group you are not in')
            const detail = everyone
              ? 'Everyone who signs in here'
              : group
                ? 'Group'
                : 'Added by an admin. You can remove it but not change it.'
            return (
              <Line
                key={`g-${g.id}`}
                icon={everyone ? <Globe aria-hidden size={14} /> : <Users aria-hidden size={14} />}
                name={name}
                detail={detail}
                end={
                  <>
                    {group && !everyone ? (
                      <LevelPicker
                        items={roles}
                        label={`Role for ${name}`}
                        value={g.level}
                        disabled={busy}
                        onChange={(level) =>
                          change(
                            { kind: 'group-level', id: g.id, level },
                            `${name} is now ${LEVEL_LABELS[level]}`,
                            { kind: 'group-level', id: g.id, level: g.level },
                          )
                        }
                      />
                    ) : (
                      <span className="tw:px-2 tw:text-sm" style={{ color: T.textMuted }}>
                        {LEVEL_LABELS[g.level]}
                      </span>
                    )}
                    <RemoveButton
                      label={`Remove ${name}`}
                      disabled={busy}
                      onClick={() =>
                        group
                          ? change({ kind: 'remove-group', id: g.id }, `Removed ${name}`, {
                              kind: 'add-group',
                              id: g.id,
                              level: g.level,
                            })
                          : setConfirmRemove({ id: g.id, name })
                      }
                    />
                  </>
                }
              />
            )
          })}
        </ul>
        {users.length === 0 && grants.length === 0 && reach === 'shared' && (
          <span className="tw:text-sm" style={{ color: T.textMuted }}>
            Not shared with anyone yet.
          </span>
        )}
      </section>

      {error && (
        <FormGroup>
          <FormGroup.Error role="alert">{error}</FormGroup.Error>
        </FormGroup>
      )}
      {inlineUndo && lastChange && (
        <p
          role="status"
          className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-2 tw:text-sm"
          style={{ margin: 0, color: T.textSecondary }}
        >
          {lastChange.text}
          {lastChange.undo && (
            <ButtonInline
              onClick={() => {
                const undo = lastChange.undo
                setLastChange(null)
                undo?.()
              }}
            >
              Undo
            </ButtonInline>
          )}
        </p>
      )}

      <ConfirmAction
        open={confirmRemove !== null}
        title="Remove this group?"
        body="An admin added this group and you are not in it, so you cannot add it back yourself. Its members lose access unless they can open the artifact another way."
        confirmLabel="Remove group"
        busy={save.isPending}
        onCancel={() => setConfirmRemove(null)}
        onConfirm={() => {
          if (confirmRemove) change({ kind: 'remove-group', id: confirmRemove.id }, 'Group removed')
          setConfirmRemove(null)
        }}
      />

      <ConfirmAction
        open={confirmPublic}
        title="Make it public?"
        body={`Anyone with the link will be able to open this artifact without signing in, including people outside your organization. ${
          row.has_password
            ? 'It will ask for the password you set earlier.'
            : 'You can add a password afterwards.'
        }`}
        confirmLabel="Make public"
        busyLabel="Making public…"
        busy={link.isPending}
        tone="primary"
        onCancel={() => setConfirmPublic(false)}
        onConfirm={() => {
          setConfirmPublic(false)
          link.mutate({ artifactId: row.id, action: { from: reach, to: 'public' } })
        }}
      />
    </div>
  )
}
