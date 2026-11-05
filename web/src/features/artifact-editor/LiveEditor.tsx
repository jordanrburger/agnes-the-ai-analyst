import { Button } from '@keboola/design'
import type { Node as PmNode } from '@tiptap/pm/model'
import { EditorContent, useEditor, useEditorState } from '@tiptap/react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useBlocker, useNavigate } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { Note, useNarrow } from '../../patterns'
import { ConfirmAction } from '../../patterns/ConfirmAction'
import { DialogShell } from '../../patterns/DialogShell'
import { toast } from '../../patterns/toast'
import { KEYS, readableError, type Draft, type EditorApi, type WorkingCopy } from './api'
import { Autosaver, digest, type SaveStatus } from './autosave'
import { applyEdit } from './assistant/applyEdit'
import type { EditOperation } from './assistant/blockEdit'
import {
  AssistantBubbleAction,
  AssistantBubbleRow,
  refreshAssistantChat,
  useAssistantTab,
} from './assistantSlot'
import { InsertButton, TableToolbar } from './BlockTools'
import { BubbleToolbar } from './BubbleToolbar'
import { commentMarksKey, locateQuote } from './highlight'
import { EditorComments, useEditorComments } from './CommentsPanel'
import { captureCover, coverBlocked } from './coverCapture'
import {
  composeMarkdown,
  contentKey,
  prepare,
  verifyRoundTrip,
  writesBackSame,
  type Prepared,
} from './document'
import { downloadMarkdown } from './download'
import { EditorSidePanel, panelToggles } from './EditorSidePanel'
import { ImageDialog, LinkDialog } from './EditorDialogs'
import { editorExtensions } from './extensions'
import { detectMode, splitFrontMatter, withMode, type EditorMode } from './frontMatter'
import { isImageType, prepareImage } from './images'
import { clearLocal, readLocal, recordKey, writeLocal, type LocalRecord } from './localStore'
import { PageButton, contentStyle, surfaceStyle } from './pageSlot'
import { PreviewDialog } from './PreviewDialog'
import { PublishDialog, type PublishMemo } from './PublishDialog'
import { RebaseDialog, type RebaseOutcome, type RebaseReason } from './RebaseDialog'
import { RefusedView } from './RefusedView'
import { SlashCommands } from './SlashCommands'
import { SlashMenu, type SlashStorage } from './slashMenu'
import { captureSnapshot } from './snapshot'
import type { EditorCommentLink, EditorReadiness, EditorSlotContext, PanelTab } from './slots'
import { TopBar } from './TopBar'
import {
  applyRange,
  candidateHolds,
  insertDiagram,
  insertMarkdown,
  insertSlideBreaks,
  insertSummary,
  type RangeChange,
} from './transaction'
import { useViewportRest } from './useViewportRest'

type DialogName = 'link' | 'image' | 'publish' | 'preview' | 'discard' | 'rebase' | null

const PERSIST_MS = 300
const UNSAVEABLE =
  'The last change cannot be written as Markdown without altering it. Undo it to keep saving.'

export function LiveEditor({
  api,
  client,
  copy,
  prepared,
  userId,
}: {
  api: EditorApi
  client: ApiClient
  copy: WorkingCopy
  prepared: Prepared
  userId: string
}) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const narrow = useNarrow()
  const phoneBar = useNarrow('(max-width: 767px)')
  const rootRef = useRef<HTMLDivElement>(null)
  const height = useViewportRest(rootRef)

  const [title, setTitle] = useState(copy.title)
  const [mode, setModeState] = useState<EditorMode>(copy.mode)
  const [status, setStatus] = useState<SaveStatus>({ state: 'saved' })
  const [dialog, setDialog] = useState<DialogName>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const [ready, setReady] = useState(false)
  const [recovery, setRecovery] = useState<LocalRecord | null>(null)
  const [panelOpen, setPanelOpen] = useState(false)
  const [activeTab, setActiveTab] = useState('comments')
  const narrowRef = useRef(narrow)
  narrowRef.current = narrow
  const closeOnNarrow = useCallback(() => {
    if (narrowRef.current) setPanelOpen(false)
  }, [])
  const [generation, setGeneration] = useState(0)
  const [frontMatter, setFrontMatterState] = useState(prepared.frontMatter)
  const [localBackup, setLocalBackup] = useState(true)
  const [artifactId, setArtifactId] = useState(copy.artifact_id ?? null)
  const [baseVersion, setBaseVersion] = useState(copy.base_version ?? null)
  const resolveOnPublish = useRef(new Set<string>())
  const [busy, setBusy] = useState(false)
  const publishMemo = useRef<PublishMemo>({
    summary: '',
    keywords: '',
    summaryTouched: false,
    keywordsTouched: false,
  })
  const [behind, setBehind] = useState<{ deleted: boolean } | null>(null)
  const [rebaseReason, setRebaseReason] = useState<RebaseReason>('open')
  const [mineSnapshot, setMineSnapshot] = useState({ markdown: '', title: '' })
  const [resolving, setResolving] = useState(false)
  const [conflictHidden, setConflictHidden] = useState(false)
  const [revision, setRevision] = useState(copy.revision)
  const [publishedRevision, setPublishedRevision] = useState<number | null>(
    copy.published_revision ?? null,
  )

  const frontMatterRef = useRef(prepared.frontMatter)
  const generationRef = useRef(0)
  const listenersRef = useRef(new Set<() => void>())
  const originalRef = useRef(copy.markdown)
  const titleRef = useRef(copy.title)
  const modeRef = useRef<EditorMode>(copy.mode)
  const editedRef = useRef(false)
  const baselineRef = useRef('')
  const saverRef = useRef<Autosaver | null>(null)
  const statusRef = useRef<SaveStatus>(status)
  const leavingRef = useRef(false)
  const persistTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const filesRef = useRef<(files: File[]) => void>(() => undefined)
  const key = recordKey(userId, copy.id)

  const extensions = useMemo(
    () => [...editorExtensions({ getMode: () => modeRef.current }), SlashMenu],
    [],
  )

  const editor = useEditor(
    {
      extensions,
      content: prepared.body,
      contentType: 'markdown',
      editable: false,
      editorProps: {
        attributes: {
          'aria-label': 'Document',
          'aria-multiline': 'true',
          role: 'textbox',
          style: 'outline:none;min-height:50vh;color:var(--ds-text-primary)',
        },
        handlePaste: (_view, event) => {
          const files = Array.from(event.clipboardData?.files ?? []).filter((f) =>
            isImageType(f.type),
          )
          if (files.length === 0) return false
          event.preventDefault()
          filesRef.current(files)
          return true
        },
        handleDrop: (_view, event) => {
          const files = Array.from(event.dataTransfer?.files ?? []).filter((f) =>
            isImageType(f.type),
          )
          if (files.length === 0) return false
          event.preventDefault()
          filesRef.current(files)
          return true
        },
      },
      onUpdate: () => changedRef.current(),
    },
    [],
  )

  const read = useCallback((): Draft => {
    const markdown =
      editedRef.current && editor
        ? composeMarkdown(frontMatterRef.current, editor)
        : originalRef.current
    return { markdown, title: titleRef.current, mode: modeRef.current }
  }, [editor])

  const persist = useCallback((): Promise<void> => {
    const saver = saverRef.current
    if (!saver) return Promise.resolve()
    const content = read()
    return writeLocal(key, {
      baseServerRevision: saver.revision,
      dirty: digest(content) !== saver.acknowledged,
      lastAckHash: saver.acknowledged,
      content,
      savedAt: Date.now(),
    })
      .then(() => setLocalBackup(true))
      .catch(() => setLocalBackup(false))
  }, [key, read])

  const persistSoon = useCallback(() => {
    if (persistTimer.current) clearTimeout(persistTimer.current)
    persistTimer.current = setTimeout(() => void persist(), PERSIST_MS)
  }, [persist])

  const changedRef = useRef<() => void>(() => undefined)
  changedRef.current = () => {
    if (!editor || !saverRef.current) return
    if (!editedRef.current) {
      if (contentKey(editor) === baselineRef.current) return
      editedRef.current = true
    }
    saverRef.current.touch()
    persistSoon()
  }

  const showStatus = useCallback((next: SaveStatus) => {
    statusRef.current = next
    setStatus(next)
  }, [])

  useEffect(() => {
    if (!editor) return
    const bad = verifyRoundTrip(editor, prepared.body, () => editorExtensions())
    if (bad) {
      setRefusal(bad)
      return
    }
    baselineRef.current = contentKey(editor)
    const saver = new Autosaver({
      read,
      save: async (draft, expected) => {
        const saved = await api.save(copy.id, draft, expected)
        setRevision(saved.revision)
        if (saved.mode !== modeRef.current) {
          modeRef.current = saved.mode
          setModeState(saved.mode)
          editor.view.dispatch(editor.state.tr.setMeta('editorStyle', saved.mode))
        }
        return saved
      },
      revision: copy.revision,
      acknowledged: digest({ markdown: copy.markdown, title: copy.title, mode: copy.mode }),
      validate: (draft) => {
        if (!editedRef.current) return null
        return writesBackSame(editor, prepare(draft.markdown).body, () => editorExtensions())
          ? null
          : UNSAVEABLE
      },
      onStatus: showStatus,
      onAcknowledged: () => {
        void persist()
        void queryClient.invalidateQueries({ queryKey: KEYS.mine })
      },
    })
    saverRef.current = saver
    let live = true
    readLocal(key)
      .then((record) => {
        if (!live) return
        if (record && record.dirty && digest(record.content) !== saver.acknowledged) {
          setRecovery(record)
          return
        }
        setReady(true)
      })
      .catch(() => {
        if (!live) return
        setLocalBackup(false)
        setReady(true)
      })
    return () => {
      live = false
      saver.dispose()
      saverRef.current = null
    }
  }, [editor, api, copy, key, persist, prepared.body, queryClient, read, showStatus])

  useEffect(() => {
    const leave = (event: BeforeUnloadEvent) => {
      if (statusRef.current.state === 'saved') return
      void persist()
      event.preventDefault()
    }
    const hide = () => void persist()
    const online = () => void saverRef.current?.flush()
    const keys = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
        event.preventDefault()
        void saverRef.current?.flush().then((result) => {
          if (result === 'saved') toast.success('Saved privately')
        })
      }
    }
    window.addEventListener('beforeunload', leave)
    window.addEventListener('pagehide', hide)
    window.addEventListener('online', online)
    window.addEventListener('keydown', keys)
    return () => {
      window.removeEventListener('beforeunload', leave)
      window.removeEventListener('pagehide', hide)
      window.removeEventListener('online', online)
      window.removeEventListener('keydown', keys)
      if (persistTimer.current) {
        clearTimeout(persistTimer.current)
        persistTimer.current = null
        void persist()
      }
    }
  }, [persist])

  const empty = useEditorState({
    editor,
    selector: ({ editor: current }) => current?.isEmpty ?? true,
  })
  const history = useEditorState({
    editor,
    selector: ({ editor: current }) => ({
      canUndo: current?.can().undo() ?? false,
      canRedo: current?.can().redo() ?? false,
    }),
  })
  const [pageOpen, setPageOpen] = useState(false)
  useEffect(() => {
    const storage = (editor?.storage as unknown as { slashMenu?: SlashStorage } | undefined)
      ?.slashMenu
    if (!storage) return
    storage.onLink = () => setDialog('link')
    return () => {
      storage.onLink = null
    }
  }, [editor])

  const addFiles = useCallback(
    async (files: File[]) => {
      if (!editor) return
      for (const file of files) {
        const image = await prepareImage(file)
        if ('error' in image) {
          toast.error(image.error)
          continue
        }
        editor.chain().focus().setImage({ src: image.src, alt: image.alt }).run()
      }
    },
    [editor],
  )
  filesRef.current = (files) => void addFiles(files)

  const invalidate = useCallback(() => {
    generationRef.current += 1
    setGeneration(generationRef.current)
    for (const listener of Array.from(listenersRef.current)) listener()
  }, [])

  const applyDocument = useCallback(
    (draft: Draft, source: Prepared) => {
      if (!editor) return
      frontMatterRef.current = source.frontMatter
      setFrontMatterState(source.frontMatter)
      editor.commands.setContent(source.body, { contentType: 'markdown', emitUpdate: false })
      titleRef.current = draft.title
      modeRef.current = draft.mode
      setTitle(draft.title)
      setModeState(draft.mode)
      editor.view.dispatch(editor.state.tr.setMeta('editorStyle', draft.mode))
      invalidate()
    },
    [editor, invalidate],
  )

  const restore = () => {
    const record = recovery
    if (!record || !editor) return
    const source = prepare(record.content.markdown)
    if (source.refusal) {
      toast.error('The saved text on this device cannot be opened here.')
      void discardRecovery()
      return
    }
    applyDocument(record.content, source)
    editedRef.current = true
    setRecovery(null)
    setReady(true)
    saverRef.current?.touch()
    persistSoon()
  }

  const discardRecovery = async () => {
    await clearLocal(key).catch(() => undefined)
    invalidate()
    setRecovery(null)
    setReady(true)
  }

  const onTitle = (next: string) => {
    titleRef.current = next
    setTitle(next)
    saverRef.current?.touch()
    persistSoon()
  }

  const setFrontMatterRef = useRef<(next: string) => boolean>(() => false)
  const setFrontMatter = (next: string): boolean => {
    if (!editor || editor.isDestroyed) return false
    if (next !== '' && splitFrontMatter(next).body !== '') return false
    if (next === frontMatterRef.current) return true
    const nextMode = detectMode(next)
    frontMatterRef.current = next
    setFrontMatterState(next)
    modeRef.current = nextMode
    editedRef.current = true
    setModeState(nextMode)
    editor.view.dispatch(editor.state.tr.setMeta('editorStyle', nextMode))
    saverRef.current?.touch()
    persistSoon()
    return true
  }

  setFrontMatterRef.current = setFrontMatter

  const changeMode = (next: EditorMode) => {
    if (!editor || next === modeRef.current) return
    const rewritten = withMode(frontMatterRef.current, next)
    if (rewritten === null) {
      toast.error('The mode cannot be changed here because the document header is unusual.')
      return
    }
    setFrontMatter(rewritten)
  }

  const coverRootRef = useRef<HTMLDivElement | null>(null)

  const captureForPublish = async (expectedRevision: number): Promise<string | null> => {
    const saver = saverRef.current
    const root = coverRootRef.current
    if (!editor || !saver || !root) return null
    if (coverBlocked(editor)) return null
    const unchanged = () =>
      saverRef.current === saver &&
      saver.revision === expectedRevision &&
      digest(read()) === saver.acknowledged
    editor.setEditable(false)
    try {
      return await captureCover({ root, mode: modeRef.current, isClean: unchanged })
    } finally {
      editor.setEditable(ready && !conflict)
    }
  }

  const settle = async (): Promise<boolean> => {
    const saver = saverRef.current
    if (!saver) return false
    const result = await saver.flush()
    if (result === 'saved') return true
    if (result !== 'conflict') {
      toast.error('Your latest changes are not saved yet. Try again in a moment.')
    }
    return false
  }

  const withSettled = async (next: DialogName) => {
    setBusy(true)
    try {
      if (await settle()) setDialog(next)
    } finally {
      setBusy(false)
    }
  }

  const openRebase = async (reason: RebaseReason, deleted?: boolean) => {
    if (deleted !== undefined) setBehind({ deleted })
    setBusy(true)
    try {
      if (!(await settle())) return
      const draft = read()
      setMineSnapshot({ markdown: draft.markdown, title: draft.title })
      setRebaseReason(reason)
      setDialog('rebase')
    } finally {
      setBusy(false)
    }
  }

  const openRebaseRef = useRef(openRebase)
  openRebaseRef.current = openRebase

  useEffect(() => {
    if (!ready || !artifactId || baseVersion === null) return
    let live = true
    void api
      .versions(artifactId)
      .then((list) => {
        if (!live) return
        const liveRows = list.data.filter((row) => row.state === 'live')
        const newest = liveRows.reduce((top, row) => Math.max(top, row.number), 0)
        const deleted = !liveRows.some((row) => row.number === baseVersion)
        if (newest > baseVersion || deleted) {
          setBehind({ deleted })
          void openRebaseRef.current('open')
        }
      })
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [ready, artifactId, baseVersion, api])

  const rebased = async (outcome: RebaseOutcome) => {
    const saver = saverRef.current
    const { saved } = outcome
    if (!saver || !editor) return
    invalidate()
    if (outcome.markdown !== null) {
      const source = prepare(outcome.markdown)
      if (source.refusal) {
        saver.resolve(saved.revision)
        setRevision(saved.revision)
        setBaseVersion(saved.base_version ?? null)
        setBehind(null)
        setDialog(null)
        setRefusal(source.refusal)
        return
      }
      const draft: Draft = {
        markdown: outcome.markdown,
        title: saved.title,
        mode: saved.mode,
      }
      applyDocument(draft, source)
      originalRef.current = outcome.markdown
      editedRef.current = false
      baselineRef.current = contentKey(editor)
      saver.resolve(saved.revision, digest(draft))
      showStatus({ state: 'saved' })
      await clearLocal(key).catch(() => undefined)
    } else {
      saver.resolve(saved.revision)
    }
    setRevision(saved.revision)
    setBaseVersion(saved.base_version ?? null)
    setBehind(null)
    void queryClient.invalidateQueries({ queryKey: KEYS.mine })
    if (outcome.continuePublishing) {
      setDialog('publish')
      return
    }
    setDialog(null)
    toast.success(
      outcome.markdown === null
        ? `Your copy now sits on top of version ${saved.base_version}`
        : 'Your working copy is updated. Keep editing, then publish.',
    )
  }

  const conflict = status.state === 'conflict'
  const lockedReason = !ready
    ? 'The editor is still loading.'
    : conflict
      ? 'Someone else changed this page. Resolve the conflict first.'
      : undefined

  useEffect(() => {
    if (!conflict) setConflictHidden(false)
    else invalidate()
  }, [conflict, invalidate])

  useEffect(() => {
    editor?.setEditable(ready && !conflict)
  }, [editor, ready, conflict])

  const keepMine = async () => {
    const saver = saverRef.current
    if (!saver) return
    setResolving(true)
    try {
      const fresh = await api.get(copy.id)
      saver.resolve(fresh.revision)
      invalidate()
      setRevision(fresh.revision)
      const result = await saver.flush()
      if (result === 'saved') toast.success('Your version is saved')
    } catch (error) {
      toast.error(readableError(error, 'Could not load the current version'))
    } finally {
      setResolving(false)
    }
  }

  const loadTheirs = async () => {
    const saver = saverRef.current
    if (!saver || !editor) return
    setResolving(true)
    try {
      const fresh = await api.get(copy.id)
      const source = prepare(fresh.markdown)
      if (source.refusal) {
        toast.error(source.refusal)
        return
      }
      applyDocument({ markdown: fresh.markdown, title: fresh.title, mode: fresh.mode }, source)
      originalRef.current = fresh.markdown
      editedRef.current = false
      baselineRef.current = contentKey(editor)
      saver.resolve(
        fresh.revision,
        digest({ markdown: fresh.markdown, title: fresh.title, mode: fresh.mode }),
      )
      setRevision(fresh.revision)
      showStatus({ state: 'saved' })
      await clearLocal(key).catch(() => undefined)
    } catch (error) {
      toast.error(readableError(error, 'Could not load the current version'))
    } finally {
      setResolving(false)
    }
  }

  const discard = useMutation({
    mutationFn: async () => {
      await api.remove(copy.id)
      await clearLocal(key).catch(() => undefined)
      saverRef.current?.dispose()
      leavingRef.current = true
      statusRef.current = { state: 'saved' }
      await queryClient.invalidateQueries({ queryKey: KEYS.mine })
      leave()
    },
    meta: { errorShownInline: true },
  })

  const blocker = useBlocker({
    shouldBlockFn: () => !leavingRef.current && statusRef.current.state !== 'saved',
    enableBeforeUnload: false,
    withResolver: true,
  })

  useEffect(() => {
    if (blocker.status !== 'blocked') return
    const hold = async () => {
      if (persistTimer.current) {
        clearTimeout(persistTimer.current)
        persistTimer.current = null
      }
      await persist()
      const saver = saverRef.current
      if (saver && statusRef.current.state !== 'conflict') {
        await Promise.race([saver.flush(), new Promise((resolve) => setTimeout(resolve, 4000))])
      }
      if (statusRef.current.state === 'conflict') blocker.reset()
      else blocker.proceed()
    }
    void hold()
  }, [blocker, persist])

  const leave = () => {
    if (artifactId)
      void navigate({
        to: '/artifacts/$artifact_id',
        params: { artifact_id: artifactId },
        viewTransition: true,
      })
    else void navigate({ to: '/artifacts' })
  }

  const readiness: EditorReadiness =
    recovery !== null || !ready
      ? 'recovering'
      : conflict
        ? 'conflict'
        : dialog === 'rebase' || resolving
          ? 'rebasing'
          : status.state === 'saving'
            ? 'saving'
            : 'ready'

  const live = useRef({
    readiness,
    revision: () => saverRef.current?.revision ?? revision,
  })
  live.current = { readiness, revision: () => saverRef.current?.revision ?? revision }

  const commentLinkRef = useRef<EditorCommentLink | null>(null)
  const slotContext = useMemo<EditorSlotContext | null>(() => {
    if (!editor) return null
    return {
      editor,
      api,
      workingCopyId: copy.id,
      artifactId,
      getRevision: () => live.current.revision(),
      readiness,
      getReadiness: () => live.current.readiness,
      generation,
      getGeneration: () => generationRef.current,
      onInvalidate: (listener) => {
        listenersRef.current.add(listener)
        return () => {
          listenersRef.current.delete(listener)
        }
      },
      openPanel: (tab) => {
        setActiveTab(tab)
        setPanelOpen(true)
      },
      frontMatter,
      getFrontMatter: () => frontMatterRef.current,
      setFrontMatter: (next) => setFrontMatterRef.current(next),
      snapshot: () =>
        captureSnapshot(editor, {
          frontMatter: frontMatterRef.current,
          title: titleRef.current,
          revision: live.current.revision(),
        }),
      applyRange: (change: RangeChange) => applyRange(editor, change, () => editorExtensions()),
      insertSlideBreaks: (positions: number[]) =>
        insertSlideBreaks(editor, positions, () => editorExtensions()),
      insertSummary: (position: number, markdown: string) =>
        insertSummary(editor, position, markdown, () => editorExtensions(), modeRef.current),
      getMode: () => modeRef.current,
      insertDiagram: (position: number, figureHtml: string) =>
        insertDiagram(editor, position, figureHtml, () => editorExtensions()),
      insertMarkdown: (position: number, markdown: string) =>
        insertMarkdown(editor, position, markdown, () => editorExtensions()),
      applyEdit: (operations: EditOperation[], expected: PmNode) =>
        applyEdit(editor, operations, expected, () => editorExtensions()),
      editHolds: (candidate: PmNode) => candidateHolds(candidate, () => editorExtensions()),
      comments: artifactId
        ? {
            get: (id: string) => commentLinkRef.current?.get(id) ?? null,
            show: (id: string) => commentLinkRef.current?.show(id),
            resolve: (id: string) => commentLinkRef.current?.resolve(id),
          }
        : undefined,
    }
  }, [editor, api, copy.id, artifactId, readiness, generation, frontMatter])

  const comments = useEditorComments({
    client,
    artifactId,
    editor,
    baseVersion,
    context: slotContext,
    onShown: closeOnNarrow,
  })
  const threadsShown = comments.state.query.data?.data ?? []
  commentLinkRef.current = {
    get: (id) => {
      const thread = threadsShown.find((t) => t.id === id)
      if (!thread) return null
      const exact = (thread.selector as { exact?: unknown } | null | undefined)?.exact
      return {
        author: thread.author_name ?? null,
        quote: typeof exact === 'string' && exact.trim() ? exact : null,
        body: thread.body ?? '',
        open: thread.status === 'open',
      }
    },
    show: (id) => {
      comments.state.setActive(id)
      setActiveTab('comments')
      setPanelOpen(true)
    },
    resolve: (id) => {
      resolveOnPublish.current.add(id)
    },
  }
  const commentsTab: PanelTab | null =
    artifactId && editor
      ? {
          value: 'comments',
          label: 'Comments',
          title: 'Comments',
          body: <EditorComments ctx={comments.ctx} state={comments.state} />,
        }
      : null
  const assistantTab = useAssistantTab(slotContext)
  const tabs = [commentsTab, assistantTab].filter((tab): tab is PanelTab => tab !== null)
  const threadData = comments.state.query.data
  const commentsShown =
    panelOpen && (tabs.find((tab) => tab.value === activeTab) ?? tabs[0])?.value === 'comments'
  const activeThread = comments.state.active
  useEffect(() => {
    if (!editor || editor.isDestroyed) return
    const storage = editor.storage as unknown as {
      commentMarks?: { onOpen: ((id: string) => void) | null }
    }
    if (storage.commentMarks) storage.commentMarks.onOpen = (id) => commentLinkRef.current?.show(id)
    const marks = commentsShown
      ? (threadData?.data ?? []).flatMap((thread) => {
          if (thread.status !== 'open') return []
          const raw = thread.selector as
            | { exact?: unknown; prefix?: unknown; suffix?: unknown }
            | null
            | undefined
          if (!raw || typeof raw.exact !== 'string' || !raw.exact.trim()) return []
          const found = locateQuote(editor.state.doc, {
            exact: raw.exact,
            prefix: typeof raw.prefix === 'string' ? raw.prefix : undefined,
            suffix: typeof raw.suffix === 'string' ? raw.suffix : undefined,
          })
          return found ? [{ id: thread.id, ...found }] : []
        })
      : []
    editor.view.dispatch(
      editor.state.tr
        .setMeta(commentMarksKey, { marks, active: commentsShown ? activeThread : null })
        .setMeta('addToHistory', false),
    )
  }, [editor, commentsShown, threadData, activeThread, generation, revision])

  const linkInitial = (editor?.getAttributes('link').href as string | undefined) ?? ''

  if (refusal) {
    return <RefusedView copy={copy} reason={refusal} />
  }

  return (
    <div
      ref={rootRef}
      style={{
        position: 'relative',
        display: 'flex',
        flexDirection: 'column',
        minHeight: 0,
        height: height ? `${height}px` : '100dvh',
      }}
    >
      <TopBar
        title={title}
        onTitle={onTitle}
        status={status}
        mode={mode}
        onMode={changeMode}
        busy={busy || !ready}
        panels={panelToggles({
          tabs,
          open: panelOpen,
          active: activeTab,
          openCount: comments.state.counts?.open,
          onShow: (value) => {
            setActiveTab(value)
            setPanelOpen(true)
          },
          onClose: () => setPanelOpen(false),
        })}
        backLabel={artifactId ? 'Back to the artifact' : 'Back to Artifacts'}
        editingVersion={publishedRevision === revision ? null : baseVersion}
        publishedAs={
          publishedRevision !== null && publishedRevision === revision ? baseVersion : null
        }
        onBack={leave}
        onPreview={() => void withSettled('preview')}
        onPublish={() => void withSettled('publish')}
        onDownload={() => downloadMarkdown(titleRef.current, read().markdown)}
        onDiscard={() => setDialog('discard')}
        canDiscard={(revision > 1 || status.state !== 'saved') && publishedRevision !== revision}
        localBackup={localBackup}
        history={
          editor
            ? {
                ...history,
                lockedReason,
                onUndo: () => editor.chain().focus().undo().run(),
                onRedo: () => editor.chain().focus().redo().run(),
              }
            : undefined
        }
        pageSettings={slotContext && !phoneBar ? <PageButton context={slotContext} /> : undefined}
        onPageSettings={slotContext ? () => setPageOpen(true) : undefined}
      />
      {slotContext && phoneBar && (
        <PageButton context={slotContext} anchored open={pageOpen} onOpenChange={setPageOpen} />
      )}
      {behind && dialog !== 'rebase' && (
        <div style={{ padding: '8px 16px' }}>
          <Note
            tone="warn"
            heading={
              behind.deleted ? 'The version you started from was deleted' : 'A newer version exists'
            }
            action={{ label: 'Review it', onClick: () => void openRebase('open') }}
          >
            Compare it with your text and choose how to carry on. Nothing changes until you choose.
          </Note>
        </div>
      )}
      {status.state === 'offline' && (
        <div style={{ padding: '8px 16px' }}>
          <Note tone="warn">
            You are offline. Your changes are kept on this device and saved when you are back.
          </Note>
        </div>
      )}
      <div
        style={{
          flex: 1,
          minHeight: 0,
          display: 'grid',
          gridTemplateColumns:
            panelOpen && tabs.length > 0 && !narrow ? 'minmax(0, 1fr) 400px' : 'minmax(0, 1fr)',
        }}
      >
        {
          <div style={{ overflowY: 'auto', minHeight: 0, viewTransitionName: 'artifact-page' }}>
            <div style={surfaceStyle(frontMatter)}>
              {mode === 'slides' && (
                <p style={{ margin: '0 0 16px', fontSize: 13, color: 'var(--ds-text-muted)' }}>
                  Slides: each page break starts a new slide.
                </p>
              )}
              {empty && ready && (
                <p
                  aria-hidden
                  style={{
                    position: 'absolute',
                    margin: 0,
                    pointerEvents: 'none',
                    color: 'var(--ds-text-muted)',
                  }}
                >
                  Start writing, or type / to add a heading, list or table.
                </p>
              )}
              <div ref={coverRootRef} style={contentStyle(frontMatter)}>
                <EditorContent editor={editor} />
              </div>
            </div>
          </div>
        }
        {panelOpen && tabs.length > 0 && narrow && (
          <EditorSidePanel tabs={tabs} active={activeTab} onClose={() => setPanelOpen(false)} />
        )}
        {panelOpen && tabs.length > 0 && !narrow && (
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              minHeight: 0,
              padding: 'var(--space-3) var(--space-4) 0',
              borderLeft: '1px solid var(--ds-border)',
              background: 'var(--ds-surface)',
            }}
          >
            <EditorSidePanel tabs={tabs} active={activeTab} onClose={() => setPanelOpen(false)} />
          </div>
        )}
      </div>
      {editor && (
        <>
          <SlashCommands
            editor={editor}
            mode={mode}
            lockedReason={lockedReason}
            onImage={() => setDialog('image')}
          />
          <TableToolbar editor={editor} lockedReason={lockedReason} />
          <InsertButton editor={editor} lockedReason={lockedReason} />
        </>
      )}
      {editor && (
        <BubbleToolbar
          editor={editor}
          mode={mode}
          onLink={() => setDialog('link')}
          extra={slotContext ? (open) => <AssistantBubbleAction onOpen={open} /> : undefined}
          agnesRow={
            slotContext
              ? (back) => <AssistantBubbleRow context={slotContext} onBack={back} />
              : undefined
          }
        />
      )}

      {dialog === 'link' && editor && (
        <LinkDialog
          initial={linkInitial}
          onClose={() => setDialog(null)}
          onApply={(href) => {
            editor.chain().focus().extendMarkRange('link').setLink({ href }).run()
            setDialog(null)
          }}
          onRemove={() => {
            editor.chain().focus().extendMarkRange('link').unsetLink().run()
            setDialog(null)
          }}
        />
      )}
      {dialog === 'image' && editor && (
        <ImageDialog
          onClose={() => setDialog(null)}
          onInsert={(image) => {
            editor.chain().focus().setImage(image).run()
            setDialog(null)
          }}
        />
      )}
      {dialog === 'preview' && (
        <PreviewDialog
          api={api}
          workingCopyId={copy.id}
          revision={saverRef.current?.revision ?? revision}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === 'publish' && (
        <PublishDialog
          api={api}
          memo={publishMemo}
          target={{
            id: copy.id,
            artifactId,
            baseVersion,
            revision: saverRef.current?.revision ?? revision,
            publishedRevision,
          }}
          onPublished={(result) => {
            publishMemo.current = {
              summary: '',
              keywords: '',
              summaryTouched: false,
              keywordsTouched: false,
            }
            setPublishedRevision(saverRef.current?.revision ?? revision)
            setArtifactId(result.artifact_id)
            setBaseVersion(result.version)
            for (const id of resolveOnPublish.current) {
              const thread = threadsShown.find((t) => t.id === id)
              if (!thread) continue
              comments.state.status.mutate({
                thread,
                body: { status: 'addressed', addressed_in_version: result.version },
                done: 'Comment resolved',
              })
            }
            resolveOnPublish.current.clear()
            void queryClient.invalidateQueries({ queryKey: KEYS.mine })
            if (assistantTab) refreshAssistantChat(slotContext)
          }}
          onKeepEditing={() => setDialog(null)}
          onBehind={(deleted) => void openRebase('publish', deleted)}
          onClose={() => setDialog(null)}
          captureCover={() => captureForPublish(saverRef.current?.revision ?? revision)}
        />
      )}
      {dialog === 'rebase' && artifactId && (
        <RebaseDialog
          api={api}
          copyId={copy.id}
          artifactId={artifactId}
          reason={rebaseReason}
          baseDeleted={behind?.deleted ?? false}
          mine={mineSnapshot}
          getRevision={() => saverRef.current?.revision ?? revision}
          onResolved={(outcome) => void rebased(outcome)}
          onStale={() => {
            saverRef.current?.markConflict()
            setConflictHidden(false)
            setDialog(null)
          }}
          onClose={() => setDialog(null)}
        />
      )}
      <ConfirmAction
        open={dialog === 'discard'}
        title="Discard your unpublished changes?"
        body="Your unpublished text is deleted. Published versions are not affected."
        confirmLabel="Discard"
        busyLabel="Discarding…"
        busy={discard.isPending}
        error={discard.isError ? readableError(discard.error, 'Could not discard it') : undefined}
        onCancel={() => setDialog(null)}
        onConfirm={() => discard.mutate()}
      />
      {recovery && (
        <DialogShell
          open
          title="Restore your unsaved changes?"
          body={
            recovery.baseServerRevision === copy.revision
              ? 'This browser has changes that were never saved to the server.'
              : 'This browser has changes made on an older copy. The saved copy has changed since.'
          }
          onDismiss={() => void discardRecovery()}
          actions={
            <>
              <Button type="button" variant="invisible" onClick={() => void discardRecovery()}>
                Use the saved copy
              </Button>
              <Button type="button" variant="primary" onClick={restore}>
                Restore my changes
              </Button>
            </>
          }
        />
      )}
      {conflict && conflictHidden && (
        <div style={{ position: 'absolute', top: 64, left: 0, right: 0, padding: '0 16px' }}>
          <Note
            tone="warn"
            heading="This document changed somewhere else"
            action={{ label: 'Choose a version', onClick: () => setConflictHidden(false) }}
          >
            Saving is paused until you choose.
          </Note>
        </div>
      )}
      {conflict && !conflictHidden && (
        <DialogShell
          open
          title="This document changed somewhere else"
          body="It was saved from another tab or window. Your text is still here. Choose which version to keep."
          onDismiss={() => setConflictHidden(true)}
          actions={
            <>
              <Button
                type="button"
                variant="invisible"
                onClick={() => downloadMarkdown(titleRef.current, read().markdown)}
              >
                Download mine
              </Button>
              <Button
                type="button"
                variant="secondary"
                disabled={resolving}
                onClick={() => void loadTheirs()}
              >
                Load the other version
              </Button>
              <Button
                type="button"
                variant="primary"
                disabled={resolving}
                onClick={() => void keepMine()}
              >
                Keep mine
              </Button>
            </>
          }
        />
      )}
    </div>
  )
}
