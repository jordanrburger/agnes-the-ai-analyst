import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import {
  KEYS,
  type ArtifactDetail,
  type ArtifactDetailApi,
  type PageContext,
  type PersonMatch,
  type ShareTarget,
} from './api'
import type { Reach } from './access'
import {
  CHECKING,
  leftOutOf,
  leftOutText,
  outcomeLine,
  allowedText,
  partialToast,
  personOutcomes,
  savePreview,
  saveRefusal,
  skippedIds,
  waitingForData,
  type LeftOut,
  type OutcomeLine,
} from '../share-dialog/outcome'
import { useShareCheck } from '../share-dialog/useShareCheck'
import type { AllowTarget, DataApprovalWrite } from '../data-approvals/AllowData'
import type { RevokeTarget } from '../data-approvals/RevokeApproval'
import { extendsEnd, hasEnded } from './accessEnds'
import {
  SharingConflict,
  SharingSaveFailure,
  readSharing,
  reconcileSharing,
  roleRank,
  saveSharing,
  draftWithoutSkipped,
  sharingCheckBody,
  linkUnsaved,
  sharingDirty,
  sharingDraft,
  sharingSummary,
  audienceEndChanges,
  foreignEndLimit,
  grantChanges,
  type PasswordMode,
  type SharingDraft,
  type SharingRole,
  type SharingSnapshot,
} from './sharing'

export interface ArtifactSharingOptions {
  client: ArtifactDetailApi
  artifact?: ArtifactDetail
  context?: PageContext
  enabled?: boolean
  brand?: string
}
export function useArtifactSharing({
  client,
  artifact,
  context,
  enabled = true,
  brand = 'this instance',
}: ArtifactSharingOptions) {
  const queryClient = useQueryClient()
  const id = artifact?.id ?? ''
  const owner = context ? { name: context.owner_label, you: context.is_owner } : null
  const audienceSummary = (value: SharingDraft): string => sharingSummary(value, brand, owner)
  const canShare = Boolean(
    context && (context.level === 'owner' || context.level === 'admin') && !artifact?.trashed_at,
  )
  const active = enabled && canShare && Boolean(id)
  const state = useQuery({
    queryKey: [...KEYS.share(id), 'editor'],
    queryFn: () => readSharing(client, id),
    enabled: active,
  })
  const [baseline, setBaseline] = useState<SharingSnapshot | null>(null)
  const [pending, setPending] = useState<SharingDraft | null>(null)
  const [busy, setBusy] = useState(false)
  const saving = useRef(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<string | null>(null)
  const [endProblems, setEndProblems] = useState<Record<string, string>>({})
  const [query, setQuery] = useState('')
  const [term, setTerm] = useState('')
  useEffect(() => {
    const timer = window.setTimeout(() => setTerm(query.trim()), 250)
    return () => window.clearTimeout(timer)
  }, [query])
  const people = useQuery({
    queryKey: ['artifact-sharing-people', term],
    queryFn: () => client.searchPeople(term),
    enabled: active && term.length >= 2,
  })
  useEffect(() => {
    setBaseline(null)
    setPending(null)
    setProblem(null)
    setFeedback(null)
    setEndProblems({})
    setQuery('')
    setLeftOut([])
    setAllowing(null)
    setRevoking(null)
  }, [id, enabled])
  const actual = state.data?.artifact.id === id ? state.data : null
  const saved = actual ? sharingDraft(actual) : null
  const draft = pending ?? saved
  const dirty = Boolean(draft && saved && sharingDirty(draft, saved))
  const [allowing, setAllowing] = useState<AllowTarget | null>(null)
  const [revoking, setRevoking] = useState<RevokeTarget | null>(null)
  const [leftOut, setLeftOut] = useState<LeftOut[]>([])
  const check = useShareCheck({
    id,
    body: active && draft && saved ? sharingCheckBody(saved, draft) : null,
    revision: actual?.state.share_generation ?? null,
    post: client.checkSharing,
  })
  const skipped = check.fresh ? skippedIds(check.data) : new Set<string>()
  const effective = saved && draft ? draftWithoutSkipped(saved, draft, skipped) : draft
  const linkPending = Boolean(saved && draft && saved.audience !== draft.audience)
  const refusal = dirty
    ? saveRefusal(check, {
        changes: Boolean(effective && saved && sharingDirty(effective, saved)),
        refusalHolds: !linkPending,
      })
    : undefined
  const outcomeOf = personOutcomes(check.data)
  const personOf = (userId: string) =>
    draft?.grants.find((g) => g.kind === 'person' && g.id === userId && !g.removed)
  const waiting =
    active && check.fresh
      ? waitingForData(check.data, (userId) => {
          const person = personOf(userId)
          return Boolean(person) && !hasEnded(person?.endsAt)
        })
      : null
  const linkWaits = Boolean(draft && saved && linkUnsaved(draft, saved))
  const startAllowing = () => {
    if (!waiting || linkWaits || busy) return
    setAllowing({
      people: waiting.ids.map((userId) => ({
        id: userId,
        name: personOf(userId)?.name ?? 'A person',
        isNew: !saved?.grants.some((held) => held.key === `person:${userId}`),
      })),
      tables: waiting.tables.tables,
      fingerprint: waiting.tables.fingerprint,
    })
  }
  const clearLeftOut = (key: string) =>
    setLeftOut((current) => current.filter((p) => p.key !== key))
  const edit = (change: (value: SharingDraft) => SharingDraft) => {
    if (!draft || busy || !active) return
    if (!baseline && actual) setBaseline(actual)
    setPending(change(draft))
    setProblem(null)
    setFeedback(null)
    setEndProblems({})
  }
  const addPerson = (person: PersonMatch) => {
    clearLeftOut(person.user_id)
    edit((value) => {
      const existing = value.grants.find(
        (g) =>
          g.kind === 'person' &&
          (g.id === person.user_id || g.email?.toLowerCase() === person.email.toLowerCase()),
      )
      if (existing)
        return {
          ...value,
          grants: value.grants.map((g) => (g.key === existing.key ? { ...g, removed: false } : g)),
        }
      return {
        ...value,
        grants: [
          ...value.grants,
          {
            key: `person:${person.user_id}`,
            kind: 'person',
            id: person.user_id,
            name: person.name || person.email,
            email: person.email,
            level: 'read',
            isEveryone: false,
            locked: false,
            foreign: false,
            removed: false,
          },
        ],
      }
    })
  }
  const addGroup = (group: ShareTarget) =>
    edit((value) => {
      const existing = value.grants.find((g) => g.kind === 'group' && g.id === group.id)
      if (existing)
        return {
          ...value,
          grants: value.grants.map((g) => (g.key === existing.key ? { ...g, removed: false } : g)),
        }
      return {
        ...value,
        grants: [
          ...value.grants,
          {
            key: `group:${group.id}`,
            kind: 'group',
            id: group.id,
            name: group.name,
            level: 'read',
            isEveryone: group.is_everyone,
            locked: false,
            foreign: false,
            removed: false,
          },
        ],
      }
    })
  const changeRole = (key: string, level: SharingRole) => {
    clearLeftOut(key.replace(/^person:/, ''))
    edit((value) => ({
      ...value,
      grants: value.grants.map((g) => {
        const held = baseline
          ? sharingDraft(baseline).grants.find((item) => item.key === key)
          : saved?.grants.find((item) => item.key === key)
        return g.key === key &&
          !g.locked &&
          (!g.isEveryone || level === 'read') &&
          (!g.foreign || (held && roleRank(level) <= roleRank(held.level)))
          ? { ...g, level }
          : g
      }),
    }))
  }
  const remove = (key: string) =>
    edit((value) => ({
      ...value,
      grants: value.grants.map((g) => (g.key === key && !g.locked ? { ...g, removed: true } : g)),
    }))
  const undo = (key: string) =>
    edit((value) => ({
      ...value,
      grants: value.grants.map((g) => (g.key === key ? { ...g, removed: false } : g)),
    }))
  const setEnds = (key: string, endsAt: string | null) =>
    edit((value) => {
      const held = baseline ? sharingDraft(baseline) : saved
      const grant =
        key !== 'everyone'
          ? value.grants.find((g) => g.key === key)
          : value.audience === 'everyone'
            ? undefined
            : value.grants.find((g) => g.isEveryone && !g.removed)
      if (grant && extendsEnd(foreignEndLimit(held, grant), endsAt)) return value
      return {
        ...value,
        ...(key === 'public' ? { publicEndsAt: endsAt } : {}),
        ...(key === 'everyone' ? { everyoneEndsAt: endsAt } : {}),
        grants: value.grants.map((g) =>
          g.key === key && !g.removed && !g.locked && !g.isEveryone ? { ...g, endsAt } : g,
        ),
      }
    })
  const setAudience = (audience: Reach) =>
    edit((value) =>
      audience === 'public' && !context?.public_links ? value : { ...value, audience },
    )
  const setPasswordMode = (passwordMode: PasswordMode) =>
    edit((value) => ({ ...value, passwordMode }))
  const setPassword = (password: string) => edit((value) => ({ ...value, password }))
  const publish = (next: SharingSnapshot) => {
    queryClient.setQueryData([...KEYS.share(id), 'editor'], next)
    queryClient.setQueryData(KEYS.detail(id), { artifact: next.artifact, context: next.context })
    queryClient.setQueryData(KEYS.context(id), next.context)
    queryClient.setQueryData(KEYS.share(id), next.state)
  }
  const save = async (approval?: DataApprovalWrite) => {
    if (!draft || !actual || saving.current || !active) return
    if (!approval && (!dirty || refusal)) return
    saving.current = true
    setBusy(true)
    setProblem(null)
    setEndProblems({})
    setLeftOut([])
    const nameOf = (userId: string) =>
      draft.grants.find((g) => g.kind === 'person' && g.id === userId)?.name ?? 'A person'
    try {
      const { outcomes, ...next } = await saveSharing(client, baseline ?? actual, draft, approval)
      const left = leftOutOf(outcomes, nameOf)
      publish(next)
      setBaseline(null)
      setPending(null)
      setLeftOut(left)
      setFeedback(
        left.length > 0
          ? `${approval ? `${allowedText(approval.approve_data.length)} ` : ''}${partialToast(
              left,
              Boolean(approval) ||
                sharingDirty(
                  draftWithoutSkipped(
                    sharingDraft(baseline ?? actual),
                    draft,
                    new Set(left.map((p) => p.key)),
                  ),
                  sharingDraft(baseline ?? actual),
                ),
            )}`
          : approval
            ? allowedText(approval.approve_data.length)
            : 'Sharing saved.',
      )
      void queryClient.invalidateQueries({ queryKey: KEYS.detail(id) })
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Could not save sharing.'
      const endField = error instanceof SharingSaveFailure ? error.endField : undefined
      if (error instanceof SharingSaveFailure) setLeftOut(leftOutOf(error.outcomes, nameOf))
      if (endField?.key) {
        setProblem(null)
        setEndProblems({ [endField.key]: endField.message })
      } else setProblem(message)
      try {
        const current = await readSharing(client, id)
        publish(current)
        if (!(error instanceof SharingConflict)) {
          const reconciled = reconcileSharing(
            sharingDraft(baseline ?? actual),
            draft,
            sharingDraft(current),
            error instanceof SharingSaveFailure ? error.committedAudience : undefined,
          )
          setBaseline(current)
          setPending(reconciled)
        }
        setFeedback(
          approval && !dirty
            ? null
            : `Sharing was not fully saved. Current access: ${audienceSummary(sharingDraft(current))}. Your unsaved changes are still here.`,
        )
      } catch (refreshError) {
        if (refreshError instanceof SharingConflict) {
          setProblem(refreshError.message)
          setFeedback('Current access has been refreshed. Your conflicting draft is preserved.')
        } else {
          setFeedback('Current access could not be refreshed. Retry before saving again.')
        }
      }
    } finally {
      saving.current = false
      setBusy(false)
      if (approval) {
        setAllowing(null)
        check.retry()
      }
    }
  }
  const afterRevoke = async () => {
    if (!actual || !draft) return
    setBusy(true)
    try {
      const current = await readSharing(client, id)
      const next = pending
        ? reconcileSharing(sharingDraft(baseline ?? actual), draft, sharingDraft(current))
        : null
      publish(current)
      setBaseline(next ? current : null)
      setPending(next)
    } catch (error) {
      setProblem(
        error instanceof SharingConflict
          ? error.message
          : 'Current access could not be refreshed. Retry before saving again.',
      )
    } finally {
      setBusy(false)
      check.retry()
    }
  }
  const cancel = () => {
    if (busy) return
    setPending(null)
    setBaseline(null)
    setProblem(null)
    setFeedback(null)
    setEndProblems({})
    void state.refetch()
  }
  const retry = async () => {
    const result = await state.refetch()
    if (result.error) setProblem(result.error.message)
    else if (!pending) setProblem(null)
  }
  return {
    saved,
    draft,
    groups: actual?.groups ?? [],
    loading: active && state.isPending,
    error: problem ?? state.error?.message ?? null,
    dirty,
    busy,
    canShare,
    publicLinks: context?.public_links ?? false,
    ownerLabel: context?.owner_label ?? '',
    savedUrl: actual?.artifact.url ?? artifact?.url ?? '',
    query,
    setQuery,
    people: term.length >= 2 ? (people.data ?? []) : [],
    searchLoading: people.isFetching,
    searchError: people.error?.message ?? null,
    addPerson,
    addGroup,
    changeRole,
    remove,
    undo,
    allowedRoles: (grant: SharingDraft['grants'][number]): SharingRole[] => {
      if (grant.locked) return [grant.level]
      const cap = grant.isEveryone ? 'read' : (grant.maxRole ?? 'manage')
      return (['read', 'contribute', 'manage'] as SharingRole[]).filter(
        (level) => roleRank(level) <= roleRank(cap),
      )
    },
    setEnds,
    endLimit: (grant: SharingDraft['grants'][number]): string | undefined =>
      foreignEndLimit(baseline ? sharingDraft(baseline) : saved, grant),
    endProblems,
    setAudience,
    setPasswordMode,
    setPassword,
    save,
    cancel,
    retry,
    savedSummary: saved ? audienceSummary(saved) : (context?.reach.who.text ?? ''),
    afterSaving: draft
      ? savePreview({
          refused: Boolean(refusal && check.data?.refused),
          changes: Boolean(effective && saved && sharingDirty(effective, saved)),
          left: check.fresh ? leftOutText(check.data) : '',
          separator: ' · ',
          text: [
            audienceSummary(effective ?? draft),
            ...(saved?.audience === draft.audience ? ['Audience unchanged'] : []),
            ...audienceEndChanges(saved, draft),
            ...grantChanges(saved, effective ?? draft),
            ...(draft.audience === 'public' && draft.passwordMode !== 'keep'
              ? [
                  draft.passwordMode === 'remove'
                    ? 'Password removed'
                    : draft.hasPassword
                      ? 'Password changed'
                      : 'Password added',
                ]
              : []),
          ].join(' · '),
        })
      : '',
    feedback,
    check,
    linkPending,
    refusal,
    waitingCount: waiting?.ids.length ?? 0,
    linkUnsaved: linkWaits,
    allowing,
    startAllowing,
    stopAllowing: () => {
      if (!busy) setAllowing(null)
    },
    allowData: (write: DataApprovalWrite) => save(write),
    revoking,
    stopRevoking: () => setRevoking(null),
    afterRevoke,
    revokeOf: (grant: SharingDraft['grants'][number]): (() => void) | null => {
      if (grant.kind !== 'person' || grant.removed || !check.data?.data_tables) return null
      const held = actual?.state.users?.find((u) => u.user_id === grant.id)?.data_approval
      if (!held || !outcomeOf(grant)?.approved_by) return null
      return () =>
        setRevoking({
          id: held.id,
          person: grant.name,
          artifact: artifact?.title ? `“${artifact.title}”` : 'this artifact',
        })
    },
    leftOut,
    dismissLeftOut: clearLeftOut,
    outcomeLineOf: (grant: SharingDraft['grants'][number]): OutcomeLine | null => {
      if (grant.kind !== 'person' || grant.removed) return null
      const isNew = !saved?.grants.some((held) => held.key === grant.key)
      const outcome = outcomeOf(grant)
      if (outcome) return outcomeLine(outcome, isNew)
      return isNew && check.checking && check.data?.shared_data
        ? { text: CHECKING, attention: false }
        : null
    },
  }
}
export type ArtifactSharing = ReturnType<typeof useArtifactSharing>
export type UseArtifactSharing = ArtifactSharing
