import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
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
import { DEPLOYMENTS_QUERY_KEY, DETAIL_QUERY_KEY } from '../data-app-detail/keys'
import {
  compareOptions,
  resolveCompare,
  type CompareOption,
  type DraftRef,
  type Viewing,
} from './compareOptions'
import { draftBranchFor } from './draftBranch'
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
  draftBranch: string
  pushAddress: () => Promise<string>
  gone: boolean
  notice: string | null
  editorVersion: number
  saved: { count: number; reload: CommitResult['reload'] } | null
  isDraft: boolean
  canEdit: boolean
  locked: boolean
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

const NO_BUFFERS: Record<string, string> = {}

function currentEmail(): string {
  try {
    return readBootstrap().user.email ?? ''
  } catch {
    return ''
  }
}

function ownsBranch(branch: string | null | undefined, mine: string): boolean {
  return Boolean(branch) && (branch === mine || branch?.replace(/-\d$/, '') === mine)
}

function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

export function useCodeSession({
  api,
  app,
  slug,
  locked = false,
  initialPath = '',
  onDraftCreated,
}: {
  api: ApiClient
  app: DataAppDetail
  slug: string
  locked?: boolean
  initialPath?: string
  onDraftCreated?: (draftSlug: string, path: string) => void
}): CodeSession {
  const client = useMemo(() => dataAppCodeApi(api), [api])
  const queryClient = useQueryClient()
  const [activeSlug, setActiveSlug] = useState(slug)
  const [picked, setPicked] = useState(initialPath)
  const [showDiff, setShowDiff] = useState(false)
  const [buffers, setBuffers] = useState<Record<string, string>>({})
  const [conflict, setConflict] = useState<CodeConflict | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [editorVersion, setEditorVersion] = useState(0)
  const [createdDraft, setCreatedDraft] = useState<string | null>(null)
  const [reviewRange, setReviewRange] = useState<ReviewRange | null>(null)
  const [saved, setSaved] = useState<CodeSession['saved']>(null)
  const [pendingConflicts, setPendingConflicts] = useState<UpdateConflicts | null>(null)
  const [choices, setChoices] = useState<Record<string, Resolution>>({})
  const [publishNote, setPublishNote] = useState<string | null>(null)
  const [viewing, setViewingState] = useState<Viewing>({ kind: 'mine' })
  const [compareKey, setCompareKey] = useState<string | null>(null)
  const [summariesOn, setSummariesOn] = useState(false)
  const onDraft = Boolean(app.is_draft) || activeSlug !== slug
  const liveSlug = app.parent_slug ?? slug
  const isMine = viewing.kind === 'mine'
  const editable = isMine && Boolean(app.can_edit) && app.repo_mode !== 'external' && !locked
  const viewRef =
    viewing.kind === 'draft' ? viewing.slug : viewing.kind === 'mine' ? undefined : viewing.kind

  const detailClient = useMemo(() => dataAppDetailApi(api), [api])
  const parent = useQuery({
    queryKey: DETAIL_QUERY_KEY(liveSlug),
    queryFn: () => detailClient.get(liveSlug),
    enabled: Boolean(app.can_edit) && liveSlug !== slug,
  })
  const deploymentsQuery = useQuery({
    queryKey: DEPLOYMENTS_QUERY_KEY(liveSlug),
    queryFn: () => detailClient.deployments(liveSlug),
    enabled: Boolean(app.can_edit),
  })
  const mineTree = useQuery({
    queryKey: CODE_TREE_KEY(activeSlug, undefined, undefined),
    queryFn: () => client.tree(activeSlug, {}),
  })
  const mineChanges = useQuery({
    queryKey: CODE_CHANGES_KEY(activeSlug, undefined, undefined),
    queryFn: () => client.changes(activeSlug, {}),
    refetchOnWindowFocus: true,
    refetchInterval: 60_000,
  })
  const myEmailBranch = draftBranchFor(currentEmail())
  const draftRefs = useMemo<DraftRef[]>(() => {
    const listed = (app.is_draft ? parent.data?.drafts : app.drafts) ?? []
    return listed.map((draft) => ({
      slug: draft.slug,
      who: draft.branch ?? draft.slug,
      mine: onDraft ? draft.slug === activeSlug : ownsBranch(draft.branch, myEmailBranch),
    }))
  }, [app.is_draft, app.drafts, parent.data, onDraft, activeSlug, myEmailBranch])
  const mainAhead = (mineChanges.data?.undeployed_main.length ?? 0) > 0
  const compareChoices = useMemo(
    () =>
      compareOptions(viewing, {
        drafts: draftRefs,
        deployments: deploymentsQuery.data?.deployments ?? [],
        behind: Boolean(mineChanges.data?.behind),
        mainAhead,
        onDraft,
      }),
    [viewing, draftRefs, deploymentsQuery.data, mineChanges.data, mainAhead, onDraft],
  )
  const compare = resolveCompare(compareChoices, compareKey)
  const compareBase = compare.ref || undefined
  const tree = useQuery({
    queryKey: CODE_TREE_KEY(activeSlug, viewRef, compareBase),
    queryFn: () => client.tree(activeSlug, { ref: viewRef, base: compareBase }),
  })
  const entries = tree.data?.entries
  const openPath =
    picked ||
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
    enabled: Boolean(sha && openPath),
    placeholderData: (previous) => (previous?.path === openPath ? previous : undefined),
  })
  const baseFile = useQuery({
    queryKey: CODE_FILE_KEY(activeSlug, baseSha, openPath),
    queryFn: () => client.file(activeSlug, openPath, baseSha),
    enabled: Boolean(showDiff && baseSha && openPath && entry?.status === 'M'),
  })
  const changes = mineChanges
  const viewChanges = useQuery({
    queryKey: CODE_CHANGES_KEY(activeSlug, compareBase, viewRef),
    queryFn: () => client.changes(activeSlug, { base: compareBase, head: viewRef }),
  })
  const theirDraft = viewing.kind === 'draft' ? viewing.slug : null
  const theirChanges = useQuery({
    queryKey: CODE_CHANGES_KEY(activeSlug, undefined, theirDraft ?? ''),
    queryFn: () => client.changes(activeSlug, { head: theirDraft ?? undefined }),
    enabled: theirDraft !== null,
  })
  const others = draftRefs.filter((draft) => !draft.mine)
  const summaryQueries = useQueries({
    queries: others.map((draft) => ({
      queryKey: CODE_CHANGES_KEY(activeSlug, undefined, draft.slug),
      queryFn: () => client.changes(activeSlug, { head: draft.slug }),
      enabled: summariesOn,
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

  const commit = useMutation({
    mutationFn: async (
      build: (base: string) => {
        manifest: Omit<CommitManifest, 'base'>
        parts: Record<string, Blob>
      },
    ): Promise<{ target: string; result: CommitResult; paths: string[]; created: boolean }> => {
      let createdNow = false
      let target = activeSlug
      let base = mineSha
      if (!onDraft) {
        const draft = await client.createDraft(liveSlug, draftBranchFor(currentEmail()))
        target = draft.slug
        setActiveSlug(draft.slug)
        setNotice(`Created your draft ${draft.slug}`)
        createdNow = true
        base = (await client.tree(target, {})).sha
      }
      const { manifest, parts } = build(base)
      const result = await client.commit(target, { ...manifest, base }, parts)
      const paths = manifest.ops.flatMap((op) =>
        op.op === 'put' || op.op === 'restore' ? [op.path] : op.op === 'move' ? [op.to] : [],
      )
      return { target, result, paths, created: createdNow }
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
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
  })

  const edit = useCallback(
    (path: string, text: string) => {
      setBuffers((current) => {
        const next = { ...current }
        if (file.data && file.data.path === path && file.data.text === text) delete next[path]
        else next[path] = text
        return next
      })
    },
    [file.data],
  )

  const discard = useCallback((path: string) => {
    setBuffers((current) => {
      const next = { ...current }
      delete next[path]
      return next
    })
    setEditorVersion((version) => version + 1)
  }, [])

  const save = useCallback(async () => {
    const paths = Object.keys(buffers)
    if (paths.length === 0) return true
    const snapshot = { ...buffers }
    try {
      await commit.mutateAsync((_base) => {
        const parts: Record<string, Blob> = {}
        const ops = paths.map((path, index) => {
          const part = `p${index}`
          parts[part] = new Blob([snapshot[path] ?? ''], { type: 'text/plain' })
          return { op: 'put' as const, path, part }
        })
        return { manifest: { message: null, ops }, parts }
      })
    } catch {
      return false
    }
    setBuffers((current) => {
      const next = { ...current }
      for (const path of paths) if (next[path] === snapshot[path]) delete next[path]
      return next
    })
    return true
  }, [buffers, commit])

  const revertFile = useCallback(
    async (path: string) => {
      const from = mineTree.data?.base_sha ?? undefined
      if (!from) return
      try {
        await commit.mutateAsync((_base) => ({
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
        await commit.mutateAsync((_base) => ({ manifest: { message: null, ops }, parts }))
      } catch {
        return false
      }
      const removed = new Map<string, string | null>()
      for (const op of ops) {
        if (op.op === 'delete') removed.set(op.path, null)
        if (op.op === 'move') removed.set(op.from, op.to)
      }
      setBuffers((current) => {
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
    mutationFn: async (resolutions: Record<string, Resolution>) => {
      const main = (await client.tree(activeSlug, { ref: 'main' })).sha
      return client.update(activeSlug, { base: mineSha, main, resolutions })
    },
    onSuccess: async (result) => {
      setPendingConflicts(null)
      setChoices({})
      await settle(activeSlug, [])
      setSaved((current) => ({ count: (current?.count ?? 0) + 1, reload: result.reload }))
    },
    onError: (error) => {
      const found = updateConflicts(error)
      setChoices({})
      if (found) setPendingConflicts(found)
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
  })

  const update = useCallback(
    async (resolutions: Record<string, Resolution> = {}) => {
      try {
        await updateMutation.mutateAsync(resolutions)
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
      if (pendingConflicts?.conflicts.every((conflict) => conflict.path in next)) void update(next)
    },
    [choices, pendingConflicts, update],
  )

  const cancelUpdate = useCallback(() => {
    setPendingConflicts(null)
    setChoices({})
    updateMutation.reset()
  }, [updateMutation])

  const publishMutation = useMutation({
    mutationFn: () => client.publish(liveSlug, activeSlug, mineSha),
    onSuccess: (result) => setPublishNote(result.draft_removed ? null : PUBLISH_STARTING_NOTE),
    meta: { success: { inPlace: true }, errorShownInline: true },
  })

  const dirty = Object.keys(buffers).length > 0
  const setViewing = useCallback((next: Viewing) => {
    setViewingState(next)
    setCompareKey(null)
    setPicked('')
    setShowDiff(false)
    setReviewRange(null)
  }, [])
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

  const draftBranch = activeSlug.startsWith(`${liveSlug}--`)
    ? activeSlug.slice(liveSlug.length + 2)
    : draftBranchFor(currentEmail())

  const reloadFromServer = useCallback(() => {
    const paths = conflict?.paths ?? []
    setBuffers((current) => {
      const next = { ...current }
      for (const path of paths) delete next[path]
      return next
    })
    setConflict(null)
    setEditorVersion((version) => version + 1)
    void queryClient.invalidateQueries({ queryKey: CODE_KEY_ROOT(activeSlug) })
  }, [activeSlug, conflict, queryClient])

  const gone = onDraft && isMine && (isNotFound(tree.error) || isNotFound(file.error))
  const viewGone = !isMine && (isNotFound(tree.error) || isNotFound(viewChanges.error))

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
    mineChanges,
    theirChanges,
    summaries,
    loadSummaries,
    viewGone,
    onDraft,
    openPath,
    open: setPicked,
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
    notice,
    editorVersion,
    saved,
    isDraft: onDraft,
    canEdit: Boolean(app.can_edit),
    locked,
    behind: changes.data?.behind ?? null,
    update,
    updating: updateMutation.isPending,
    updateError:
      updateMutation.error && !updateConflicts(updateMutation.error) ? updateMutation.error : null,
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
