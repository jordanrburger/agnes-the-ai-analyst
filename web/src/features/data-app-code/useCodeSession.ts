import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { readBootstrap } from '../../bootstrap'
import type { DataAppDetail } from '../data-app-detail/types'
import {
  dataAppCodeApi,
  staleBasePaths,
  type CodeChanges,
  type CodeFile,
  type CodeTree,
  type CommitManifest,
  type PublishResult,
  type Resolution,
  type UpdateConflicts,
  updateConflicts,
  type CommitOp,
  type CommitResult,
} from './api'
import { dataAppDetailApi } from '../data-app-detail/api'
import { forSave, toLf, usesCrlf } from './lineEndings'
import { DEPLOYMENTS_QUERY_KEY, DETAIL_QUERY_KEY } from '../data-app-detail/keys'
import {
  compareOptions,
  resolveCompare,
  type CompareOption,
  type DraftRef,
  type Viewing,
} from './compareOptions'
import { draftBranchFor, isMyDraftBranch } from './draftBranch'
import { CODE_CHANGES_KEY, CODE_FILE_KEY, CODE_KEY_ROOT, CODE_TREE_KEY } from './keys'

export interface DraftSummary {
  files: number | null
  at: string | null
}

export interface CodeConflict {
  paths: string[]
}

export interface ReviewRange {
  base: string
  head: string
}

export interface CodeSession {
  slug: string
  liveSlug: string
  editable: boolean
  viewing: Viewing
  setViewing: (next: Viewing) => void
  compare: CompareOption
  compareChoices: CompareOption[]
  setCompare: (key: string) => void
  draftRefs: DraftRef[]
  mainAhead: boolean
  liveDeployed: boolean
  mineChanges: UseQueryResult<CodeChanges>
  theirChanges: UseQueryResult<CodeChanges>
  summaries: Record<string, DraftSummary>
  loadSummaries: (on: boolean) => void
  viewGone: boolean
  onDraft: boolean
  openPath: string
  open: (path: string) => void
  showDiff: boolean
  setShowDiff: (on: boolean) => void
  tree: UseQueryResult<CodeTree>
  file: UseQueryResult<CodeFile>
  baseFile: UseQueryResult<CodeFile>
  changes: UseQueryResult<CodeChanges>
  viewChanges: UseQueryResult<CodeChanges>
  reviewRange: ReviewRange | null
  setReviewRange: (range: ReviewRange | null) => void
  rangeChanges: UseQueryResult<CodeChanges>
  buffers: Record<string, string>
  dirty: boolean
  edit: (path: string, text: string) => void
  save: () => Promise<boolean>
  saving: boolean
  saveError: unknown
  discard: (path: string) => void
  revertFile: (path: string) => Promise<void>
  conflict: CodeConflict | null
  reloadFromServer: () => void
  apply: (ops: CommitOp[], parts?: Record<string, Blob>, openAfter?: string) => Promise<boolean>
  resetError: () => void
  draftBranch: string | null
  pushAddress: () => Promise<string>
  gone: boolean
  noCode: boolean
  notice: string | null
  editorVersion: number
  saved: { count: number; reload: CommitResult['reload'] } | null
  isDraft: boolean
  canEdit: boolean
  foreignDraft: string | null
  locked: boolean
  startError: string | null
  retryStart: () => void
  behind: CodeChanges['behind']
  update: (resolutions?: Record<string, Resolution>) => Promise<boolean>
  updating: boolean
  updateError: unknown
  pendingConflicts: UpdateConflicts | null
  choices: Record<string, Resolution>
  resolve: (path: string, decision: Resolution) => void
  cancelUpdate: () => void
  publish: () => Promise<PublishResult>
  publishing: boolean
  publishError: unknown
  publishNote: string | null
  resetPublishError: () => void
}

export const PUBLISH_STARTING_NOTE =
  'Published. The app is still starting; your draft stays until it serves.'

export const PUBLISH_KEPT_NEWER_NOTE =
  'Published. Your draft got newer changes while it went live, so it stays with them.'

const NO_BUFFERS: Record<string, string> = {}

interface Buffer {
  text: string
  sha: string
  crlf: boolean
  order: number
}

interface PendingUpdate extends UpdateConflicts {
  base: string
  main: string
}

function isStaleUpdate(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    ((error.status === 409 && error.detail === 'draft_moved') ||
      (error.status === 400 && error.detail === 'invalid_update'))
  )
}

export const UPDATED_MEANTIME_NOTE = 'The draft was updated in the meantime'

function currentEmail(): string {
  try {
    return readBootstrap().user.email ?? ''
  } catch {
    return ''
  }
}

function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

export function useCodeSession({
  api,
  app,
  slug,
  locked = false,
  active = true,
  othersReadOnly = false,
  initialPath = '',
  initialView,
  onDraftCreated,
}: {
  api: ApiClient
  app: DataAppDetail | undefined
  slug: string
  locked?: boolean
  active?: boolean
  othersReadOnly?: boolean
  initialPath?: string
  initialView?: string
  onDraftCreated?: (draftSlug: string, path: string) => void
}): CodeSession {
  const client = useMemo(() => dataAppCodeApi(api), [api])
  const queryClient = useQueryClient()
  const [activeSlug, setActiveSlug] = useState(slug)
  const [picked, setPicked] = useState(initialPath)
  const [carried, setCarried] = useState<string | null>(null)
  const [showDiff, setShowDiff] = useState(false)
  const [drafts, setDrafts] = useState<Record<string, Buffer>>({})
  const editOrder = useRef(0)
  const movedTo = useRef<string | null>(null)
  const [conflict, setConflict] = useState<CodeConflict | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [editorVersion, setEditorVersion] = useState(0)
  const [createdDraft, setCreatedDraft] = useState<string | null>(null)
  const [reviewRange, setReviewRange] = useState<ReviewRange | null>(null)
  const [saved, setSaved] = useState<CodeSession['saved']>(null)
  const [pendingConflicts, setPendingConflicts] = useState<PendingUpdate | null>(null)
  const lastUpdate = useRef<{ base: string; main: string } | null>(null)
  const [chosenBranch, setActiveBranch] = useState<string | null>(null)
  const activeBranch = chosenBranch ?? (app?.is_draft ? (app?.draft_branch ?? null) : null)
  const [startError, setStartError] = useState<{ slug: string; message: string } | null>(null)
  const [choices, setChoices] = useState<Record<string, Resolution>>({})
  const [publishNote, setPublishNote] = useState<string | null>(null)
  const [viewing, setViewingState] = useState<Viewing>(() =>
    initialView === 'live' || initialView === 'main' ? { kind: initialView } : { kind: 'mine' },
  )
  const wantedDraft = useRef(
    initialView && initialView !== 'live' && initialView !== 'main' ? initialView : null,
  )
  const [compareKey, setCompareKey] = useState<string | null>(null)
  const [summariesOn, setSummariesOn] = useState(false)
  const onDraft = Boolean(app?.is_draft) || activeSlug !== slug
  const liveSlug = app?.parent_slug ?? slug
  const isMine = viewing.kind === 'mine'
  const myEmail = currentEmail()
  const foreignDraft =
    othersReadOnly &&
    app?.is_draft &&
    activeSlug === slug &&
    !isMyDraftBranch(app?.draft_branch, myEmail)
      ? (app?.draft_branch ?? slug)
      : null
  const canEdit = Boolean(app?.can_edit) && foreignDraft === null
  const editable = isMine && canEdit && app?.repo_mode !== 'external' && !locked
  const viewRef =
    viewing.kind === 'draft' ? viewing.slug : viewing.kind === 'mine' ? undefined : viewing.kind

  const detailClient = useMemo(() => dataAppDetailApi(api), [api])
  const parent = useQuery({
    queryKey: DETAIL_QUERY_KEY(liveSlug),
    queryFn: () => detailClient.get(liveSlug),
    enabled: active && Boolean(app?.can_edit) && liveSlug !== slug,
  })
  const deploymentsQuery = useQuery({
    queryKey: DEPLOYMENTS_QUERY_KEY(liveSlug),
    queryFn: () => detailClient.deployments(liveSlug),
    enabled: active && Boolean(app?.can_edit),
  })
  const mineTree = useQuery({
    queryKey: CODE_TREE_KEY(activeSlug, undefined, undefined),
    queryFn: () => client.tree(activeSlug, {}),
    enabled: active,
  })
  const mineChanges = useQuery({
    queryKey: CODE_CHANGES_KEY(activeSlug, undefined, undefined),
    queryFn: () => client.changes(activeSlug, {}),
    enabled: active,
    refetchOnWindowFocus: true,
    refetchInterval: active ? 60_000 : false,
  })
  const draftRefs = useMemo<DraftRef[]>(() => {
    const listed = (app?.is_draft ? parent.data?.drafts : app?.drafts) ?? []
    return listed.map((draft) => ({
      slug: draft.slug,
      who: draft.branch ?? draft.slug,
      mine: onDraft ? draft.slug === activeSlug : isMyDraftBranch(draft.branch, myEmail),
    }))
  }, [app?.is_draft, app?.drafts, parent.data, onDraft, activeSlug, myEmail])
  const draftsKnown =
    active && Boolean(app) && (!app?.is_draft || !parent.isPending || parent.fetchStatus === 'idle')
  useEffect(() => {
    const wanted = wantedDraft.current
    if (!wanted || !draftsKnown) return
    wantedDraft.current = null
    const draft = draftRefs.find((ref) => ref.slug === wanted)
    if (draft?.mine) return
    setViewingState({ kind: 'draft', slug: wanted, who: draft?.who ?? wanted })
  }, [draftRefs, draftsKnown])
  const mainAhead = (mineChanges.data?.undeployed_main.length ?? 0) > 0
  const liveApp = app?.is_draft ? parent.data : app
  const liveDeployed = liveApp ? Boolean(liveApp.deployed_sha) : true
  const compareChoices = useMemo(
    () =>
      compareOptions(viewing, {
        drafts: draftRefs,
        deployments: deploymentsQuery.data?.deployments ?? [],
        behind: Boolean(mineChanges.data?.behind),
        mainAhead,
        onDraft,
        liveDeployed,
      }),
    [viewing, draftRefs, deploymentsQuery.data, mineChanges.data, mainAhead, onDraft, liveDeployed],
  )
  const compare = resolveCompare(compareChoices, compareKey)
  const compareBase = compare.ref || undefined
  const tree = useQuery({
    queryKey: CODE_TREE_KEY(activeSlug, viewRef, compareBase),
    queryFn: () => client.tree(activeSlug, { ref: viewRef, base: compareBase }),
    enabled: active,
  })
  const entries = tree.data?.entries
  const carriedEntries =
    carried !== null && picked === carried
      ? entries?.filter((candidate) => candidate.path === picked)
      : undefined
  const pickedGone =
    carriedEntries !== undefined &&
    !carriedEntries.some((candidate) => candidate.status !== 'D') &&
    (carriedEntries.length > 0 || !tree.data?.truncated)
  const viewKey = `${activeSlug}:${viewRef ?? ''}`
  const openPath =
    (pickedGone ? '' : picked) ||
    entries?.find((entry) => !entry.binary && entry.status !== 'D')?.path ||
    entries?.find((entry) => entry.status !== 'D')?.path ||
    ''
  const sha = tree.data?.sha
  const baseSha = tree.data?.base_sha ?? undefined
  const mineSha = mineTree.data?.sha ?? ''
  const entry = entries?.find((candidate) => candidate.path === openPath)
  const file = useQuery({
    queryKey: CODE_FILE_KEY(activeSlug, sha, openPath),
    queryFn: () => client.file(activeSlug, openPath, sha),
    enabled: active && Boolean(sha && openPath),
    placeholderData: (previous, previousQuery) =>
      previous?.path === openPath && previousQuery?.meta?.view === viewKey ? previous : undefined,
    meta: { view: viewKey },
  })
  const baseFile = useQuery({
    queryKey: CODE_FILE_KEY(activeSlug, baseSha, openPath),
    queryFn: () => client.file(activeSlug, openPath, baseSha),
    enabled: active && Boolean(showDiff && baseSha && openPath && entry?.status === 'M'),
  })
  const changes = mineChanges
  const viewChanges = useQuery({
    queryKey: CODE_CHANGES_KEY(activeSlug, compareBase, viewRef),
    queryFn: () => client.changes(activeSlug, { base: compareBase, head: viewRef }),
    enabled: active,
  })
  const theirDraft = viewing.kind === 'draft' ? viewing.slug : null
  const theirChanges = useQuery({
    queryKey: CODE_CHANGES_KEY(activeSlug, undefined, theirDraft ?? ''),
    queryFn: () => client.changes(activeSlug, { head: theirDraft ?? undefined }),
    enabled: active && theirDraft !== null,
  })
  const others = draftRefs.filter((draft) => !draft.mine)
  const summaryQueries = useQueries({
    queries: others.map((draft) => ({
      queryKey: CODE_CHANGES_KEY(activeSlug, undefined, draft.slug),
      queryFn: () => client.changes(activeSlug, { head: draft.slug }),
      enabled: active && summariesOn,
      retry: false,
    })),
  })
  const summaries: Record<string, DraftSummary> = {}
  others.forEach((draft, index) => {
    const data = summaryQueries[index]?.data
    summaries[draft.slug] = {
      files: data ? data.files.length : null,
      at:
        data?.commits
          .map((commit) => commit.at)
          .sort()
          .at(-1) ?? null,
    }
  })

  const rangeChanges = useQuery({
    queryKey: CODE_CHANGES_KEY(activeSlug, reviewRange?.base, reviewRange?.head),
    queryFn: () => client.changes(activeSlug, reviewRange ?? {}),
    enabled: reviewRange !== null,
  })

  const settle = useCallback(
    async (target: string, paths: string[]) => {
      const fresh = await queryClient.fetchQuery({
        queryKey: CODE_TREE_KEY(target, undefined, undefined),
        queryFn: () => client.tree(target, {}),
        staleTime: 0,
      })
      await Promise.all([
        ...paths.map((path) =>
          queryClient.fetchQuery({
            queryKey: CODE_FILE_KEY(target, fresh.sha, path),
            queryFn: () => client.file(target, path, fresh.sha),
          }),
        ),
        queryClient.invalidateQueries({ queryKey: [...CODE_KEY_ROOT(target), 'changes'] }),
        queryClient.invalidateQueries({ queryKey: [...CODE_KEY_ROOT(target), 'tree'] }),
      ])
    },
    [client, queryClient],
  )

  const startDraft = useCallback(
    (target: string) => {
      setStartError(null)
      detailClient.deploy(target, true).then(
        () => queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(target) }),
        (error: unknown) => setStartError({ slug: target, message: humanError(error) }),
      )
    },
    [detailClient, queryClient],
  )

  const commit = useMutation({
    mutationFn: async (
      build: () => {
        manifest: Omit<CommitManifest, 'base'>
        parts: Record<string, Blob>
        base?: string
      },
    ): Promise<{ target: string; result: CommitResult; paths: string[]; created: boolean }> => {
      let createdNow = false
      let switched = false
      let target = activeSlug
      let base = mineSha
      movedTo.current = null
      if (!onDraft) {
        const existing = (app?.drafts ?? []).find((draft) => isMyDraftBranch(draft.branch, myEmail))
        if (existing) {
          target = existing.slug
          setActiveBranch(existing.branch ?? null)
          setNotice(`Saved to your draft ${existing.slug}`)
          switched = true
        } else {
          const draft = await client.createDraft(liveSlug, draftBranchFor(myEmail))
          target = draft.slug
          setActiveBranch(draft.branch)
          setNotice(`Created your draft ${draft.slug}`)
          createdNow = true
        }
        setActiveSlug(target)
        movedTo.current = target
        if (createdNow || !base) base = (await client.tree(target, {})).sha
      }
      const built = build()
      let result: CommitResult
      try {
        result = await client.commit(
          target,
          { ...built.manifest, base: built.base || base },
          built.parts,
        )
      } finally {
        if (createdNow) startDraft(target)
      }
      const paths = built.manifest.ops.flatMap((op) =>
        op.op === 'put' || op.op === 'restore' ? [op.path] : op.op === 'move' ? [op.to] : [],
      )
      return { target, result, paths, created: createdNow || switched }
    },
    onSuccess: async ({ target, paths, result, created }) => {
      setConflict(null)
      await settle(target, paths)
      if (created) setCreatedDraft(target)
      setSaved((current) => ({ count: (current?.count ?? 0) + 1, reload: result.reload }))
    },
    onError: (error) => {
      const paths = staleBasePaths(error)
      if (paths) setConflict({ paths })
      if (movedTo.current) setCreatedDraft(movedTo.current)
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
  })

  const edit = useCallback(
    (path: string, text: string) => {
      setDrafts((current) => {
        const opened = file.data && file.data.path === path ? file.data : undefined
        const prior = current[path]
        const crlf = prior?.crlf ?? usesCrlf(opened?.text ?? '')
        const next = { ...current }
        if (opened && toLf(opened.text ?? '') === text) delete next[path]
        else
          next[path] = {
            text,
            sha: prior?.sha ?? opened?.sha ?? '',
            crlf,
            order: prior?.order ?? (editOrder.current += 1),
          }
        return next
      })
    },
    [file.data],
  )

  const buffers = useMemo(
    () => Object.fromEntries(Object.entries(drafts).map(([path, draft]) => [path, draft.text])),
    [drafts],
  )

  const discard = useCallback((path: string) => {
    setDrafts((current) => {
      const next = { ...current }
      delete next[path]
      return next
    })
    setEditorVersion((version) => version + 1)
  }, [])

  const save = useCallback(async () => {
    const paths = Object.keys(drafts)
    if (paths.length === 0) return true
    const snapshot = { ...drafts }
    const oldest = Object.values(snapshot)
      .filter((draft) => draft.sha)
      .sort((a, b) => a.order - b.order)[0]
    let savedAt: string
    try {
      const done = await commit.mutateAsync(() => {
        const parts: Record<string, Blob> = {}
        const ops = paths.map((path, index) => {
          const part = `p${index}`
          parts[part] = new Blob(
            [forSave(snapshot[path]?.text ?? '', snapshot[path]?.crlf ?? false)],
            {
              type: 'text/plain',
            },
          )
          return { op: 'put' as const, path, part }
        })
        return { manifest: { message: null, ops }, parts, base: oldest?.sha }
      })
      savedAt = done.result.sha
    } catch {
      return false
    }
    setDrafts((current) => {
      const next = { ...current }
      for (const path of paths) {
        const draft = next[path]
        if (!draft) continue
        if (draft.text === snapshot[path]?.text) delete next[path]
        else next[path] = { ...draft, sha: savedAt }
      }
      return next
    })
    return true
  }, [drafts, commit])

  const revertFile = useCallback(
    async (path: string) => {
      const from = mineTree.data?.base_sha ?? undefined
      if (!from) return
      try {
        await commit.mutateAsync(() => ({
          manifest: { message: null, ops: [{ op: 'restore', path, from }] },
          parts: {},
        }))
      } catch {
        return
      }
      discard(path)
    },
    [mineTree.data, commit, discard],
  )

  const apply = useCallback(
    async (ops: CommitOp[], parts: Record<string, Blob> = {}, openAfter?: string) => {
      try {
        await commit.mutateAsync(() => ({ manifest: { message: null, ops }, parts }))
      } catch {
        return false
      }
      const removed = new Map<string, string | null>()
      for (const op of ops) {
        if (op.op === 'delete') removed.set(op.path, null)
        if (op.op === 'move') removed.set(op.from, op.to)
      }
      setDrafts((current) => {
        const next = { ...current }
        for (const path of removed.keys()) delete next[path]
        return next
      })
      setPicked((current) => {
        if (openAfter) return openAfter
        if (!removed.has(current)) return current
        return removed.get(current) ?? ''
      })
      setEditorVersion((version) => version + 1)
      return true
    },
    [commit],
  )

  const updateMutation = useMutation({
    mutationFn: async ({
      resolutions,
      pinned,
    }: {
      resolutions: Record<string, Resolution>
      pinned?: { base: string; main: string }
    }) => {
      const base = pinned?.base ?? mineSha
      const main = pinned?.main ?? (await client.tree(activeSlug, { ref: 'main' })).sha
      lastUpdate.current = { base, main }
      return client.update(activeSlug, { base, main, resolutions })
    },
    onSuccess: async (result) => {
      setPendingConflicts(null)
      setChoices({})
      await settle(activeSlug, [])
      setSaved((current) => ({ count: (current?.count ?? 0) + 1, reload: result.reload }))
    },
    onError: async (error) => {
      const found = updateConflicts(error)
      setChoices({})
      if (found && lastUpdate.current) {
        setPendingConflicts({ ...found, ...lastUpdate.current })
        return
      }
      if (!isStaleUpdate(error)) return
      setPendingConflicts(null)
      setNotice(UPDATED_MEANTIME_NOTE)
      await settle(activeSlug, [])
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
  })

  const update = useCallback(
    async (
      resolutions: Record<string, Resolution> = {},
      pinned?: { base: string; main: string },
    ) => {
      try {
        await updateMutation.mutateAsync({ resolutions, pinned })
        return true
      } catch {
        return false
      }
    },
    [updateMutation],
  )

  const resolve = useCallback(
    (path: string, decision: Resolution) => {
      const next = { ...choices, [path]: decision }
      setChoices(next)
      if (pendingConflicts?.conflicts.every((conflict) => conflict.path in next))
        void update(next, { base: pendingConflicts.base, main: pendingConflicts.main })
    },
    [choices, pendingConflicts, update],
  )

  const stillBehind = Boolean(mineChanges.data?.behind)
  useEffect(() => {
    if (!pendingConflicts || stillBehind) return
    setPendingConflicts(null)
    setChoices({})
  }, [pendingConflicts, stillBehind])

  const wasLocked = useRef(locked)
  useEffect(() => {
    if (wasLocked.current && !locked) {
      setPendingConflicts(null)
      setChoices({})
    }
    wasLocked.current = locked
  }, [locked])

  const cancelUpdate = useCallback(() => {
    setPendingConflicts(null)
    setChoices({})
    updateMutation.reset()
  }, [updateMutation])

  const publishMutation = useMutation({
    mutationFn: () => client.publish(liveSlug, activeSlug, mineSha),
    onSuccess: (result) => {
      setPublishNote(
        result.draft_removed
          ? null
          : result.draft_has_newer
            ? PUBLISH_KEPT_NEWER_NOTE
            : PUBLISH_STARTING_NOTE,
      )
      if (!result.draft_removed)
        return queryClient.invalidateQueries({ queryKey: CODE_KEY_ROOT(activeSlug) })
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
  })

  const dirty = Object.keys(drafts).length > 0
  const setViewing = useCallback(
    (next: Viewing) => {
      setViewingState(next)
      setCompareKey(null)
      setPicked(openPath)
      setCarried(openPath || null)
      setShowDiff(false)
      setReviewRange(null)
    },
    [openPath],
  )
  const open = useCallback((path: string) => {
    setPicked(path)
    setCarried(null)
  }, [])
  useEffect(() => {
    if (!pickedGone) return
    setCarried(null)
    setPicked('')
  }, [pickedGone])
  const landed = carried !== null && file.data?.path === carried && !file.isPlaceholderData
  useEffect(() => {
    if (landed) setCarried(null)
  }, [landed])
  const setCompare = useCallback((key: string) => setCompareKey(key), [])
  const loadSummaries = useCallback((on: boolean) => setSummariesOn(on), [])
  useEffect(() => {
    if (!createdDraft || dirty || !onDraftCreated) return
    setCreatedDraft(null)
    onDraftCreated(createdDraft, openPath)
  }, [createdDraft, dirty, onDraftCreated, openPath])

  const resetError = useCallback(() => commit.reset(), [commit])

  const pushAddress = useCallback(
    async () => (await dataAppDetailApi(api).pushAddress(activeSlug)).git_clone_url,
    [api, activeSlug],
  )

  const draftBranch =
    activeBranch ??
    (app?.drafts ?? []).find((draft) => isMyDraftBranch(draft.branch, myEmail))?.branch ??
    null

  const retryStart = useCallback(() => {
    if (startError) startDraft(startError.slug)
  }, [startError, startDraft])

  const reloadFromServer = useCallback(() => {
    const paths = conflict?.paths ?? []
    const kept = Object.entries(drafts).filter(([path]) => !paths.includes(path))
    setDrafts((current) => {
      const next = { ...current }
      for (const path of paths) delete next[path]
      return next
    })
    setConflict(null)
    setEditorVersion((version) => version + 1)
    void queryClient.invalidateQueries({ queryKey: CODE_KEY_ROOT(activeSlug) })
    if (kept.length === 0) return
    void (async () => {
      try {
        const head = (await client.tree(activeSlug, {})).sha
        const moved = new Map<string, Set<string>>()
        for (const sha of new Set(kept.map(([, draft]) => draft.sha).filter(Boolean))) {
          const changed = (await client.changes(activeSlug, { base: sha, head })).files
          moved.set(sha, new Set(changed.flatMap((f) => [f.path, f.old_path ?? ''])))
        }
        setDrafts((current) => {
          const next = { ...current }
          for (const [path] of kept) {
            const draft = next[path]
            if (draft && draft.sha && !moved.get(draft.sha)?.has(path))
              next[path] = { ...draft, sha: head }
          }
          return next
        })
      } catch {
        return
      }
    })()
  }, [activeSlug, client, conflict, drafts, queryClient])

  const gone = onDraft && isMine && isNotFound(mineTree.error)
  const noCode =
    !onDraft &&
    mineTree.error instanceof ApiError &&
    mineTree.error.status === 404 &&
    mineTree.error.detail === 'ref_not_found'
  const viewGone =
    viewing.kind === 'draft' && (isNotFound(tree.error) || isNotFound(viewChanges.error))

  const missingPath = !gone && isNotFound(file.error) ? openPath : ''
  const tellMissing = onDraft && isMine
  useEffect(() => {
    if (!missingPath) return
    if (tellMissing && missingPath !== carried)
      setNotice(`${missingPath} no longer exists in this draft`)
    setCarried(null)
    const others = (entries ?? []).filter(
      (candidate) => candidate.path !== missingPath && candidate.status !== 'D',
    )
    setPicked(others.find((candidate) => !candidate.binary)?.path ?? others[0]?.path ?? '')
  }, [missingPath, tellMissing, entries, carried])

  return {
    slug: activeSlug,
    liveSlug,
    editable,
    viewing,
    setViewing,
    compare,
    compareChoices,
    setCompare,
    draftRefs,
    mainAhead,
    liveDeployed,
    mineChanges,
    theirChanges,
    summaries,
    loadSummaries,
    viewGone,
    onDraft,
    openPath,
    open,
    showDiff,
    setShowDiff,
    tree,
    file,
    baseFile,
    changes,
    viewChanges,
    reviewRange,
    setReviewRange,
    rangeChanges,
    buffers: isMine ? buffers : NO_BUFFERS,
    dirty,
    edit,
    save,
    saving: commit.isPending,
    saveError: commit.error && !staleBasePaths(commit.error) ? commit.error : null,
    discard,
    revertFile,
    conflict,
    reloadFromServer,
    apply,
    resetError,
    draftBranch,
    pushAddress,
    gone,
    noCode,
    notice,
    editorVersion,
    saved,
    isDraft: onDraft,
    canEdit,
    foreignDraft,
    locked,
    startError: startError?.message ?? null,
    retryStart,
    behind: changes.data?.behind ?? null,
    update: (resolutions?: Record<string, Resolution>) => update(resolutions),
    updating: updateMutation.isPending,
    updateError:
      updateMutation.error &&
      !updateConflicts(updateMutation.error) &&
      !isStaleUpdate(updateMutation.error)
        ? updateMutation.error
        : null,
    pendingConflicts,
    choices,
    resolve,
    cancelUpdate,
    publish: () => publishMutation.mutateAsync(),
    publishing: publishMutation.isPending,
    publishError: publishMutation.error,
    publishNote,
    resetPublishError: () => publishMutation.reset(),
  }
}
