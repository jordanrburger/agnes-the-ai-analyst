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
import { sameEnd } from './accessEnds'
import {
  SharingConflict,
  SharingSaveFailure,
  readSharing,
  reconcileSharing,
  roleRank,
  saveSharing,
  sharingDirty,
  sharingDraft,
  sharingSummary,
  endSummary,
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
  const audienceSummary = (value: SharingDraft): string => sharingSummary(value, brand)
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
  }, [id, enabled])
  const actual = state.data?.artifact.id === id ? state.data : null
  const saved = actual ? sharingDraft(actual) : null
  const draft = pending ?? saved
  const dirty = Boolean(draft && saved && sharingDirty(draft, saved))
  const edit = (change: (value: SharingDraft) => SharingDraft) => {
    if (!draft || busy || !active) return
    if (!baseline && actual) setBaseline(actual)
    setPending(change(draft))
    setProblem(null)
    setFeedback(null)
    setEndProblems({})
  }
  const addPerson = (person: PersonMatch) =>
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
  const changeRole = (key: string, level: SharingRole) =>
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
    edit((value) => ({
      ...value,
      ...(key === 'public' ? { publicEndsAt: endsAt } : {}),
      ...(key === 'everyone' ? { everyoneEndsAt: endsAt } : {}),
      grants: value.grants.map((g) =>
        g.key === key && !g.removed && !g.locked && !g.isEveryone ? { ...g, endsAt } : g,
      ),
    }))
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
  const save = async () => {
    if (!draft || !actual || !dirty || saving.current || !active) return
    saving.current = true
    setBusy(true)
    setProblem(null)
    setEndProblems({})
    try {
      const next = await saveSharing(client, baseline ?? actual, draft)
      publish(next)
      setBaseline(null)
      setPending(null)
      setFeedback('Sharing saved.')
      void queryClient.invalidateQueries({ queryKey: KEYS.detail(id) })
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Could not save sharing.'
      const endField = error instanceof SharingSaveFailure ? error.endField : undefined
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
          `Sharing was not fully saved. Current access: ${audienceSummary(sharingDraft(current))}. Your unsaved changes are still here.`,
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
    endProblems,
    setAudience,
    setPasswordMode,
    setPassword,
    save,
    cancel,
    retry,
    savedSummary: saved ? audienceSummary(saved) : (context?.reach.who.text ?? ''),
    proposedSummary: draft
      ? [
          audienceSummary(draft),
          ...(saved?.audience === draft.audience ? ['Audience unchanged'] : []),
          ...draft.grants
            .filter(
              (g) =>
                !g.removed &&
                !saved?.grants.some(
                  (held) =>
                    held.key === g.key &&
                    held.level === g.level &&
                    (g.isEveryone
                      ? sameEnd(saved?.everyoneEndsAt, draft.everyoneEndsAt)
                      : sameEnd(held.endsAt, g.endsAt)),
                ),
            )
            .map((g) => {
              const role =
                g.level === 'manage' ? 'Editor' : g.level === 'contribute' ? 'Commenter' : 'Reader'
              const ends = g.isEveryone ? draft.everyoneEndsAt : g.endsAt
              return `${g.name}: ${role}${ends ? ` · ${endSummary(ends)}` : ''}`
            }),
          ...(draft.audience === 'public' && draft.passwordMode !== 'keep'
            ? [
                draft.passwordMode === 'remove'
                  ? 'Password removed'
                  : draft.hasPassword
                    ? 'Password changed'
                    : 'Password added',
              ]
            : []),
        ].join(' · ')
      : '',
    feedback,
  }
}
export type ArtifactSharing = ReturnType<typeof useArtifactSharing>
export type UseArtifactSharing = ArtifactSharing
