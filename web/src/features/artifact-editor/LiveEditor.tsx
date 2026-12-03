import { Button, TextInput } from '@keboola/design'
import { Editor as ScratchEditor } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { EditorContent, useEditor, useEditorState } from '@tiptap/react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useBlocker, useNavigate, useRouteContext } from '@tanstack/react-router'
import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { VIEWER_KEYS, viewerApi } from '../artifact-viewer/api'
import { KEYS as DETAIL_KEYS } from '../artifact-detail/api'
import { ShareButton } from '../artifact-viewer/bar'
import type { ArtifactPanel } from './ArtifactPanels'
import type { ApiClient } from '../../api/client'
import { Note, StateView, useNarrow, type OverflowMenuItem } from '../../patterns'
import { ConfirmAction } from '../../patterns/ConfirmAction'
import { DialogShell } from '../../patterns/DialogShell'
import { toast } from '../../patterns/toast'
import {
  errorCode,
  KEYS,
  readableError,
  type Draft,
  type DraftPage,
  type EditorApi,
  type WorkingCopy,
} from './api'
import { Autosaver, digest, newestFitting, type SaveStatus } from './autosave'
import { bundleChanged, loadedBundle, servedBundle } from './bundle'
import { applyEdit } from './assistant/applyEdit'
import type { EditOperation } from './assistant/blockEdit'
import {
  ASSISTANT_TAB,
  AssistantBubbleAction,
  ClassicAssistant,
  AssistantBubbleRow,
  refreshAssistantChat,
  useAssistantSettings,
  useAssistantTab,
} from './assistantSlot'
import { holdWords, type AgnesHoldLink } from './agnesHold'
import {
  agnesChangeCount,
  clearAgnesChanges,
  markAgnesChanges,
  pendingChanges,
  showChanges,
  stepAgnesChange,
  textChanges,
} from './agnesMarks'
import { ChangePill } from '../artifact-viewer/agnesExtras'
import { passageOf, useEditorAgnes } from './agnesTab'
import { useFocusBackToAgnes } from '../agnes-panel/panel'
import { workingCopyKey } from '../agnes-panel/workingCopy'
import { InsertButton, TableToolbar } from './BlockTools'
import { BubbleToolbar } from './BubbleToolbar'
import { SpaceContext, hasSpaceContext, showsIndexNote, useSpaceContext } from './SpaceContext'
import { caretAt, commentMarksKey, flatten, locateQuote } from './highlight'
import type { EditorCaret, EditorHandle, EditorHost } from './host'
import { SlotView, slotStore } from './hostSlots'
import { EditorComments, threadPage, useEditorComments } from './CommentsPanel'
import { captureCover, coverBlocked } from './coverCapture'
import {
  composeMarkdown,
  contentKey,
  contentWritesBack,
  prepare,
  serializeContent,
  verifyRoundTrip,
  writesBackSame,
  type Prepared,
} from './document'
import { DraftPagesPanel, DraftPageRows, draftRows } from './DraftPagesPanel'
import {
  carryPanel,
  identityChanged,
  documentKey,
  effectivePanel,
  discardBody,
  receiptForOpenCopy,
  leaveAfterSave,
  startHandoff,
  usePanelPreference,
  writePanel,
} from './documentPages'
import { downloadMarkdown } from './download'
import { HANDOFF_WAIT_MS, hardNavigate } from './navigation'
import { EditorSidePanel, panelToggles } from './EditorSidePanel'
import { FormulaDialog, ImageDialog, LinkDialog } from './EditorDialogs'
import { editorExtensions } from './extensions'
import { LineKeys } from './lineKeys'
import { detectMode, splitFrontMatter, withMode, type EditorMode } from './frontMatter'
import { addFiles as addDroppedFiles } from './addFiles'
import { beginPending, hasPending, settlePending } from './pendingUpload'
import { mediaKind } from './assets'
import { clearLocal, readLocal, recordKey, writeLocal, type LocalRecord } from './localStore'
import { PageButton, contentStyle, surfaceStyle } from './pageSlot'
import { PageNavigator } from './PageNavigator'
import {
  EditorContents,
  readContentsChoice,
  useEditorPlace,
  writeContentsChoice,
} from './EditorContents'
import type { SpaceSearch } from '../artifact-viewer/contents'
import { PAGE_LINK_REFRESH, applyLink, linkTargets, type LinkTarget } from './pageLinks'
import {
  changedPages,
  draftPages,
  finishCreation,
  initialLock,
  isPageRefusal,
  liveSubpages,
  PAGES_OFF,
  pageLock,
  refusalReason,
  revalidateLock,
  shouldRevalidateLock,
  singleFlight,
  type ServerLock,
  switchDraft,
  type SwitchResult,
} from './pages'
import { PreviewDialog } from './PreviewDialog'
import { PublishDialog, type PublishMemo } from './PublishDialog'
import { RebaseDialog, type RebaseOutcome, type RebaseReason } from './RebaseDialog'
import { RefusedView } from './RefusedView'
import { SlashCommands } from './SlashCommands'
import { SlashMenu, slashMatch, type SlashStorage } from './slashMenu'
import { captureSnapshot } from './snapshot'
import { newestOf, targetReader } from './target'
import type { EditorCommentLink, EditorReadiness, EditorSlotContext, PanelTab } from './slots'
import { insideOrderedAt, insideTableAt, type FormulaKind, type FormulaTarget } from './mathNodes'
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
import { brandNames } from '../../brand'

type DialogName = 'link' | 'image' | 'formula' | 'publish' | 'preview' | 'discard' | 'rebase' | null

const PERSIST_MS = 300

function spaceFromUrl(): SpaceSearch {
  const params = new URLSearchParams(window.location.search)
  const space = params.get('space') ?? undefined
  const path = params.get('space_path') ?? undefined
  return space ? { space, ...(path ? { space_path: path } : {}) } : {}
}

const ArtifactPanels = lazy(() =>
  import('./ArtifactPanels').then((m) => ({ default: m.ArtifactPanels })),
)

function publishedHas(doc: PmNode, exact: string): boolean {
  const flat = (text: string) => text.replace(/\s+/g, ' ').trim()
  return flat(doc.textBetween(0, doc.content.size, '\n')).includes(flat(exact))
}

function atListItemEnd(editor: ScratchEditor): boolean {
  const { selection } = editor.state
  if (!selection.empty || (!editor.isActive('listItem') && !editor.isActive('taskItem')))
    return false
  const { $from } = selection
  return $from.parentOffset === $from.parent.content.size
}

function viewerHref(artifactId: string, search: SpaceSearch): string {
  const params = new URLSearchParams()
  if (search.space) params.set('space', search.space)
  if (search.space_path) params.set('space_path', search.space_path)
  const rest = params.toString()
  return `/artifacts/${encodeURIComponent(artifactId)}${rest ? `?${rest}` : ''}`
}
function withoutStay(prev: Record<string, unknown>): Record<string, unknown> {
  const rest = { ...prev }
  delete rest.stay
  return rest
}

const BUNDLE_CHECK_WINDOW_MS = 600_000
const UNSAVEABLE = 'The last change can’t be saved'
const UNDO_FIRST = 'Your last change can’t be saved. Undo it first.'
const TRAIL_LIMIT = 200

export function LiveEditor({
  api,
  client,
  copy,
  prepared,
  userId,
  host,
  caret = null,
}: {
  api: EditorApi
  client: ApiClient
  copy: WorkingCopy
  prepared: Prepared
  userId: string
  host?: EditorHost
  caret?: EditorCaret | null
}) {
  const embedded = host?.embedded === true
  const hostRef = useRef(host)
  hostRef.current = host
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const bootstrap = useRouteContext({ from: '__root__' }).bootstrap
  const readerOn = bootstrap.artifacts?.space_reader_enabled === true
  const csrfToken = bootstrap.csrf_token
  const pageId = copy.page_id ?? null
  const narrow = useNarrow()
  const phoneBar = useNarrow('(max-width: 767px)')
  const rootRef = useRef<HTMLDivElement>(null)
  const scrollerRef = useRef<HTMLDivElement>(null)
  const height = useViewportRest(rootRef)

  const [title, setTitle] = useState(copy.title)
  const [mode, setModeState] = useState<EditorMode>(copy.mode)
  const [status, setStatus] = useState<SaveStatus>({ state: 'saved' })
  const [dialog, setDialog] = useState<DialogName>(null)
  const [unsavedAsk, setUnsavedAsk] = useState<{
    kind: 'publish' | 'switch'
    quote: string | null
    go: () => void
  } | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const [ready, setReady] = useState(false)
  const [recovery, setRecovery] = useState<LocalRecord | null>(null)
  const [generation, setGeneration] = useState(0)
  const [frontMatter, setFrontMatterState] = useState(prepared.frontMatter)
  const [localBackup, setLocalBackup] = useState(true)
  const [artifactId, setArtifactId] = useState(copy.artifact_id ?? null)
  const artifactIdRef = useRef(artifactId)
  artifactIdRef.current = artifactId
  const assetsOffRef = useRef(false)
  const panelKey = documentKey(copy, artifactId)
  const preference = usePanelPreference(panelKey)
  const reloadAfterRef = useRef(false)
  const refreshSeq = useRef(0)
  const appliedSeq = useRef(0)
  const latestFresh = useRef<WorkingCopy | null>(null)
  const [handingOff, setHandingOff] = useState(false)
  const [handoffStuck, setHandoffStuck] = useState(false)
  const [newBuild, setNewBuild] = useState(false)
  const recoveredRef = useRef<() => void>(() => undefined)
  const cancelHandoff = useRef<(() => void) | null>(null)
  const handoffUrl = useRef('')
  const bundleChain = useRef<{
    controller: AbortController
    timer: ReturnType<typeof setTimeout> | null
  } | null>(null)
  const [freshProblem, setFreshProblem] = useState<DialogName>(null)
  const [draftList, setDraftList] = useState<DraftPage[]>(copy.draft_pages ?? [])
  const [baseVersion, setBaseVersion] = useState(copy.base_version ?? null)
  const [busy, setBusy] = useState(false)
  const [switchBusy, setSwitchBusy] = useState(false)
  const [serverLock, setServerLock] = useState<ServerLock | null>(() => initialLock(copy))
  const [receipt, setReceipt] = useState<{
    id: string
    title: string
    message: string | null
  } | null>(null)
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
  const switchingRef = useRef(false)
  const lockedRef = useRef(false)
  const frozenRef = useRef(false)
  const epochRef = useRef(0)
  const refreshPagesRef = useRef<() => Promise<unknown>>(() => Promise.resolve())
  const openCreatedRef = useRef<(made: { id: string; title: string }) => Promise<unknown>>(() =>
    Promise.resolve(),
  )
  const persistTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const trailRef = useRef<PmNode[]>([])
  const keptDocRef = useRef<PmNode | null>(null)
  const changesRef = useRef<(focus: PmNode | null) => void>(() => undefined)
  const filesRef = useRef<(files: File[]) => void>(() => undefined)
  const key = recordKey(userId, copy.id)

  const [formula, setFormula] = useState<{
    kind: FormulaKind
    target: FormulaTarget | null
    seed?: string
  }>({
    kind: 'inline',
    target: null,
  })
  const formulaRef = useRef<(target: FormulaTarget) => void>(() => undefined)
  formulaRef.current = (target) => {
    setFormula({ kind: target.kind, target })
    setDialog('formula')
  }

  const linkTargetsRef = useRef<LinkTarget[]>([])
  const extensions = useMemo(
    () => [
      ...editorExtensions({
        getMode: () => modeRef.current,
        onEditFormula: (target) => formulaRef.current(target),
        getLinkTargets: () => linkTargetsRef.current,
        getArtifactId: () => artifactIdRef.current,
      }),
      SlashMenu,
      LineKeys,
    ],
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
          const files = Array.from(event.clipboardData?.files ?? []).filter(
            (f) => mediaKind(f.type) !== null,
          )
          if (files.length === 0) return false
          event.preventDefault()
          filesRef.current(files)
          return true
        },
        handleDrop: (_view, event) => {
          const files = Array.from(event.dataTransfer?.files ?? []).filter(
            (f) => mediaKind(f.type) !== null,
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
    const trail = trailRef.current
    if (trail.at(-1) !== editor.state.doc) {
      trail.push(editor.state.doc)
      if (trail.length > TRAIL_LIMIT) trail.splice(1, 1)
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
    trailRef.current = [editor.state.doc]
    keptDocRef.current = editor.state.doc
    const fitted = new WeakMap<PmNode, string | null>()
    const fits = (doc: PmNode) => {
      const known = fitted.get(doc)
      if (known !== undefined) return known
      const json = doc.toJSON() as Parameters<typeof serializeContent>[1]
      const markdown = frontMatterRef.current + serializeContent(editor, json)
      const fit = contentWritesBack(json, prepare(markdown).body, () => editorExtensions())
        ? markdown
        : null
      fitted.set(doc, fit)
      return fit
    }
    const saver = new Autosaver({
      read,
      save: async (draft, expected) => {
        let saved: Awaited<ReturnType<EditorApi['save']>>
        try {
          saved = await api.save(copy.id, draft, expected)
        } catch (error) {
          if (copy.page_id && isPageRefusal(error))
            setServerLock({
              reason: refusalReason(error),
              code: errorCode(error),
              at: Date.now(),
            })
          throw error
        }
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
        if (writesBackSame(editor, prepare(draft.markdown).body, () => editorExtensions())) {
          trailRef.current = [editor.state.doc]
          keptDocRef.current = editor.state.doc
          return null
        }
        return UNSAVEABLE
      },
      salvage: (draft) => {
        const found = newestFitting(trailRef.current, fits)
        if (!found) return null
        keptDocRef.current = trailRef.current[found.index] ?? keptDocRef.current
        return { ...draft, markdown: found.value }
      },
      onStatus: showStatus,
      suspended: () => lockedRef.current,
      onRecovered: () => recoveredRef.current(),
      onAcknowledged: () => {
        void persist()
        void queryClient.invalidateQueries({ queryKey: KEYS.mine })
        if (artifactIdRef.current)
          void queryClient.invalidateQueries({ queryKey: workingCopyKey(artifactIdRef.current) })
        changesRef.current(null)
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
      event.returnValue = ''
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
  const agnesChanges = useEditorState({
    editor,
    selector: ({ editor: current }) => (current ? agnesChangeCount(current.state) : 0),
  })
  const baseText = useQuery({
    queryKey: [...KEYS.base(artifactId ?? '', pageId, baseVersion ?? 0), 'text'],
    queryFn: () => api.versionText(artifactId ?? '', baseVersion ?? 0),
    enabled: artifactId !== null && baseVersion !== null && pageId === null,
    staleTime: Infinity,
    retry: false,
  })
  const baseDoc = useMemo(() => {
    const text = baseText.data?.text
    if (text === undefined) return null
    const scratch = new ScratchEditor({
      extensions: editorExtensions(),
      content: prepare(text).body,
      contentType: 'markdown',
    })
    const doc = scratch.state.doc
    scratch.destroy()
    return doc
  }, [baseText.data])
  const [changesShown, setChangesShown] = useState(true)
  const [pending, setPending] = useState(0)
  changesRef.current = (focus) => {
    if (!editor || editor.isDestroyed) return
    if (!baseDoc) {
      if (focus) markAgnesChanges(editor, focus)
      return
    }
    if (changesShown) setPending(showChanges(editor, baseDoc, focus))
    else setPending(pendingChanges(baseDoc, editor.state.doc))
  }
  useEffect(() => {
    if (ready) changesRef.current(null)
  }, [baseDoc, ready, changesShown])
  const changeCount = baseDoc ? pending : agnesChanges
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
    async (files: File[], alt?: string) => {
      if (!editor) return
      const shown = new Map<string, number>()
      const dismissers = new Map<string, () => void>()
      const controllers = new Map<string, AbortController>()
      const watch = () => {
        for (const [id, controller] of controllers) {
          if (!hasPending(editor, id)) controller.abort()
        }
      }
      editor.on('update', watch)
      try {
        await addDroppedFiles(
          files,
          {
            artifactId: artifactIdRef.current,
            csrfToken,
            assetsOff: assetsOffRef,
            begin: (label) => {
              const id = `${Date.now()}-${Math.random().toString(36).slice(2)}`
              beginPending(editor, id, label)
              return id
            },
            settle: (id, settled) => {
              controllers.delete(id)
              settlePending(editor, id, settled)
            },
            alive: (id) => hasPending(editor, id),
            signal: (id) => {
              const controller = new AbortController()
              controllers.set(id, controller)
              return controller.signal
            },
            progress: (name, fraction) => {
              const percent = Math.round(fraction * 100)
              const last = shown.get(name)
              const key = `asset-upload:${name}`
              if (last === undefined || percent === 100 || Math.abs(percent - last) >= 10) {
                shown.set(name, percent)
                dismissers.set(
                  name,
                  toast.info(`Uploading ${name} (${percent}%)`, { id: key, timeout: 15_000 }),
                )
              }
              return () => {
                shown.delete(name)
                dismissers.get(name)?.()
                dismissers.delete(name)
              }
            },
            fail: (text) => toast.error(text),
          },
          alt,
        )
      } finally {
        editor.off('update', watch)
      }
    },
    [editor, csrfToken],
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
      clearAgnesChanges(editor)
      editor.commands.setContent(source.body, { contentType: 'markdown', emitUpdate: false })
      trailRef.current = [editor.state.doc]
      keptDocRef.current = editor.state.doc
      titleRef.current = draft.title
      modeRef.current = draft.mode
      setTitle(draft.title)
      setModeState(draft.mode)
      editor.view.dispatch(editor.state.tr.setMeta('editorStyle', draft.mode))
      invalidate()
      changesRef.current(null)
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
    if (!editor || editor.isDestroyed || frozenRef.current) return false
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
      editor.setEditable(ready && !conflict && !frozen)
    }
  }

  const settleTo = async (): Promise<'saved' | 'unsaveable' | 'no'> => {
    const saver = saverRef.current
    if (!saver) return 'no'
    const result = await saver.flush()
    if (result === 'saved') return 'saved'
    if (result === 'failed' && statusRef.current.message === UNSAVEABLE) return 'unsaveable'
    if (result !== 'conflict') {
      toast.error('Your latest changes are not saved yet. Try again in a moment.')
    }
    return 'no'
  }

  const settle = async (): Promise<boolean> => {
    const result = await settleTo()
    if (result === 'unsaveable') toast.error(UNDO_FIRST)
    return result === 'saved'
  }

  const unsavedQuote = (): string | null => {
    const kept = keptDocRef.current
    if (!editor || !kept) return null
    const after = flatten(editor.state.doc).text
    const change = textChanges(flatten(kept).text, after)[0]
    if (!change) return null
    const words = after.slice(change.from, change.to).trim() || change.removed
    if (!words) return null
    return words.length > 80 ? `${words.slice(0, 79)}…` : words
  }

  const pagesQuery = useQuery({
    queryKey: KEYS.pages(artifactId ?? ''),
    queryFn: () => api.pages(artifactId ?? ''),
    enabled: artifactId !== null,
    retry: false,
    staleTime: 15_000,
  })
  const draftsQuery = useQuery({
    queryKey: KEYS.drafts(artifactId ?? ''),
    queryFn: () => draftPages(api, artifactId ?? ''),
    enabled: artifactId !== null && pagesQuery.isSuccess,
    retry: false,
  })
  const pagesPresent =
    draftList.length > 0 ||
    (pagesQuery.data ? liveSubpages(pagesQuery.data.rows).length > 0 : false)
  const spaceSearch = spaceFromUrl()
  const place = useEditorPlace(artifactId, spaceSearch)
  const [artifactPanel, setArtifactPanel] = useState<ArtifactPanel>(null)
  const [renameSignal, setRenameSignal] = useState(0)
  const artifactView = useQuery({
    queryKey: VIEWER_KEYS.artifact(artifactId ?? ''),
    queryFn: () => viewerApi(client, artifactId ?? '').artifact(),
    enabled: artifactId !== null,
  })
  const canShare = ['manage', 'owner', 'admin'].includes(artifactView.data?.viewer?.level ?? '')
  const contentsAvailable =
    artifactId !== null && errorCode(pagesQuery.error) !== PAGES_OFF && !place.failed
  const [contentsChoice, setContentsChoice] = useState<boolean | null>(() =>
    narrow ? false : readContentsChoice(),
  )
  const contentsOpen =
    !embedded && contentsAvailable && (contentsChoice ?? (!narrow && place.hasContents))
  const setContentsOpen = (open: boolean) => {
    setContentsChoice(open)
    if (!narrow) writeContentsChoice(open)
    else if (open) writePanel(panelKey, { open: false, tab: 'comments' })
  }
  const changedQuery = useQuery({
    queryKey: KEYS.changed(artifactId ?? ''),
    queryFn: () => changedPages(api, artifactId ?? ''),
    enabled: contentsAvailable && pagesQuery.isSuccess,
    retry: false,
  })
  const panelState = effectivePanel(preference, contentsAvailable ? false : pagesPresent)
  const panelOpen =
    !embedded &&
    panelState.open &&
    !(contentsAvailable && (panelState.tab === 'pages' || panelState.tab === 'space'))
  const activeTab = panelState.tab
  const setPanel = (open: boolean, tab: string) => writePanel(panelKey, { open, tab })
  const narrowRef = useRef(narrow)
  narrowRef.current = narrow
  const closeOnNarrow = useCallback(() => {
    if (narrowRef.current) writePanel(panelKey, { open: false, tab: 'comments' })
  }, [panelKey])
  const resolveOnPublish = useRef(new Set<string>())
  const space = useSpaceContext(api, artifactId, pagesQuery.isSuccess, readerOn)
  const listLock = pageLock({
    pageId,
    pages: pagesQuery.data?.rows,
    error: pagesQuery.error,
    withTrashed: pagesQuery.data?.withTrashed,
  })
  const lockReason = listLock ?? serverLock?.reason ?? null
  const locked = lockReason !== null
  const brand = brandNames(bootstrap.instance).short
  const fullBrand = brandNames(bootstrap.instance).full
  const assistantSettings = useAssistantSettings()
  const agnesPanelOn =
    !embedded &&
    bootstrap.switches?.artifact_agnes_panel === true &&
    (artifactView.data?.viewer?.agnes_panel ?? !!artifactView.data?.viewer?.ask_url) &&
    artifactId !== null &&
    pageId === null &&
    !copy.parent_working_copy_id
  const agnesLink = useRef<AgnesHoldLink>({
    flush: async () => false,
    reload: async () => undefined,
    revision: () => 0,
  })
  const agnes = useEditorAgnes(client, {
    on: agnesPanelOn,
    artifactId,
    version: baseVersion,
    brand,
    moreTools: assistantSettings.enabled,
    link: agnesLink,
  })
  const agnesRef = useRef(agnes)
  agnesRef.current = agnes
  const agnesBusy = embedded ? host?.agnesBusy === true : agnes.busy
  const held = embedded ? host?.agnesHeld === true : agnes.held
  const hostAgnes = embedded && !!host?.onAgnes
  const frozen = locked || switchBusy || handingOff || held
  lockedRef.current = locked
  frozenRef.current = frozen

  const revalidate = useCallback(async () => {
    try {
      const outcome = await revalidateLock(() => api.get(copy.id))
      if (outcome.cleared) setServerLock(null)
      else if (outcome.blocked)
        setServerLock({
          reason: outcome.blocked.message,
          code: outcome.blocked.code,
          at: Date.now(),
        })
    } catch {
      return
    }
  }, [api, copy.id])

  useEffect(() => {
    if (shouldRevalidateLock(serverLock, listLock, pagesQuery.dataUpdatedAt, pagesQuery.isError))
      void revalidate()
  }, [serverLock, listLock, pagesQuery.dataUpdatedAt, pagesQuery.isError, revalidate])

  const checkAgain = async () => {
    await pagesQuery.refetch()
    if (serverLock) await revalidate()
  }

  const wasLocked = useRef(false)
  useEffect(() => {
    if (wasLocked.current && !locked) saverRef.current?.resume()
    wasLocked.current = locked
  }, [locked])

  const refreshPages = async () => {
    await queryClient.invalidateQueries(
      { queryKey: KEYS.pages(artifactId ?? '') },
      { throwOnError: true },
    )
    void queryClient.invalidateQueries({ queryKey: ['artifact-detail', artifactId ?? ''] })
  }

  const openCreated = async (made: { id: string; title: string }) => {
    if (!artifactId) return
    const result = await openDraft(artifactId, made.id)
    setReceipt(result.ok ? null : { ...made, message: result.message })
    return result
  }

  refreshPagesRef.current = refreshPages
  openCreatedRef.current = openCreated

  const completeCreation = useMemo(
    () =>
      singleFlight(
        (made: { id: string; title: string }) => {
          epochRef.current += 1
          const epoch = epochRef.current
          return finishCreation({
            page: made,
            record: (page) => setReceipt({ ...page, message: null }),
            refresh: refreshPagesRef.current,
            open: openCreatedRef.current,
            superseded: () => epochRef.current !== epoch,
          })
        },
        (made) => made.id,
      ),
    [],
  )

  const openDraft = async (targetArtifact: string, targetPage: string | null) => {
    epochRef.current += 1
    if (switchingRef.current) {
      return {
        ok: false,
        message: 'Another page is still opening.',
        handoff: null,
      } satisfies SwitchResult
    }
    switchingRef.current = true
    setSwitchBusy(true)
    try {
      return await switchDraft({
        artifactId: targetArtifact,
        pageId: targetPage,
        settle,
        open: (nextArtifact, nextPage) =>
          api.create({ artifact_id: nextArtifact, ...(nextPage ? { page_id: nextPage } : {}) }),
        go: async (workingCopyId) => {
          void queryClient.invalidateQueries({ queryKey: KEYS.mine })
          void queryClient.invalidateQueries({ queryKey: KEYS.drafts(targetArtifact) })
          void queryClient.invalidateQueries({ queryKey: KEYS.changed(targetArtifact) })
          await navigate({
            to: '/artifacts/edit/$working_copy_id',
            params: { working_copy_id: workingCopyId },
            search: withoutStay,
          } as never)
        },
      })
    } finally {
      switchingRef.current = false
      setSwitchBusy(false)
    }
  }

  const openCopy = async (id: string, dropping = false): Promise<boolean> => {
    if (switchingRef.current) return false
    switchingRef.current = true
    setSwitchBusy(true)
    try {
      if (dropping) {
        if (persistTimer.current) clearTimeout(persistTimer.current)
        persistTimer.current = null
        await clearLocal(key).catch(() => undefined)
        leavingRef.current = true
      } else {
        const result = await settleTo()
        if (result === 'unsaveable')
          setUnsavedAsk({
            kind: 'switch',
            quote: unsavedQuote(),
            go: () => void openCopy(id, true),
          })
        if (result !== 'saved') return false
      }
      void queryClient.invalidateQueries({ queryKey: KEYS.mine })
      await navigate({
        to: '/artifacts/edit/$working_copy_id',
        params: { working_copy_id: id },
        search: withoutStay,
      } as never)
      return true
    } catch {
      return false
    } finally {
      switchingRef.current = false
      setSwitchBusy(false)
    }
  }

  const refreshDrafts = useCallback(async (): Promise<WorkingCopy | null> => {
    refreshSeq.current += 1
    const seq = refreshSeq.current
    try {
      const fresh = await api.get(copy.id)
      if (seq > appliedSeq.current) {
        appliedSeq.current = seq
        latestFresh.current = fresh
        setDraftList(fresh.draft_pages ?? [])
      }
      return fresh
    } catch {
      return null
    }
  }, [api, copy.id])

  const leaveTo = async (url: string): Promise<void> => {
    handoffUrl.current = url
    const outcome = await leaveAfterSave(
      async () => (await saverRef.current?.flush()) ?? undefined,
      () => {
        editor?.setEditable(false)
        setHandingOff(true)
        setHandoffStuck(false)
        cancelHandoff.current?.()
        cancelHandoff.current = startHandoff(
          () => hardNavigate(url),
          () => setHandoffStuck(true),
          HANDOFF_WAIT_MS,
        )
      },
    )
    if (outcome === 'unsaved')
      toast.error('Your latest changes are not saved yet. Try again in a moment.')
  }

  const stopBundleChecks = () => {
    const chain = bundleChain.current
    if (!chain) return
    chain.controller.abort()
    if (chain.timer) clearTimeout(chain.timer)
    bundleChain.current = null
  }

  recoveredRef.current = () => {
    stopBundleChecks()
    const chain: { controller: AbortController; timer: ReturnType<typeof setTimeout> | null } = {
      controller: new AbortController(),
      timer: null,
    }
    bundleChain.current = chain
    const deadline = Date.now() + BUNDLE_CHECK_WINDOW_MS
    const check = (attempt: number) => {
      void servedBundle(chain.controller.signal)
        .catch(() => null)
        .then((served) => {
          if (chain.controller.signal.aborted) return
          if (served === null) {
            const delay = Math.min(15 * 2 ** attempt, 60) * 1000
            if (Date.now() + delay > deadline) return
            chain.timer = setTimeout(() => check(attempt + 1), delay)
            return
          }
          if (bundleChanged(loadedBundle(), served)) setNewBuild(true)
        })
    }
    check(0)
  }

  const leaveIfIdentityChanged = async (): Promise<boolean> => {
    const latest = latestFresh.current
    if (!latest) return false
    if (
      !identityChanged(
        {
          parent_working_copy_id: copy.parent_working_copy_id,
          artifact_id: artifactId,
          page_id: pageId,
        },
        latest,
      )
    )
      return false
    await leaveTo(`/artifacts/edit/${encodeURIComponent(copy.id)}`)
    return true
  }

  useEffect(
    () => () => {
      cancelHandoff.current?.()
      stopBundleChecks()
    },
    [],
  )

  useEffect(() => {
    const onFocus = () => void refreshDrafts()
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [refreshDrafts])

  const addCreated = (made: { id: string; title: string }) =>
    setDraftList((list) =>
      list.some((page) => page.id === made.id)
        ? list
        : [
            ...list,
            {
              id: made.id,
              title: made.title,
              planned_page_id: '',
              position: list.length + 1,
              revision: 1,
              updated_at: new Date().toISOString(),
            },
          ],
    )

  const openDialogFresh = async (next: DialogName) => {
    setFreshProblem(null)
    const fresh = await refreshDrafts()
    if (fresh === null) {
      setFreshProblem(next)
      return
    }
    if (next === 'publish' && (await leaveIfIdentityChanged())) return
    if (next === 'discard') setDialog('discard')
    else await withSettled(next)
  }

  const withSettled = async (next: DialogName) => {
    setBusy(true)
    try {
      const result = await settleTo()
      if (result === 'saved') setDialog(next)
      else if (result === 'unsaveable' && next === 'publish')
        setUnsavedAsk({ kind: 'publish', quote: unsavedQuote(), go: () => setDialog('publish') })
      else if (result === 'unsaveable') toast.error(UNDO_FIRST)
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
    if (!ready || !artifactId || baseVersion === null || locked) return
    let live = true
    void targetReader(api, { artifactId, pageId })
      .liveVersions()
      .then((rows) => {
        if (!live) return
        const newest = newestOf(rows)?.number ?? 0
        const deleted = !rows.some((row) => row.number === baseVersion)
        if (newest > baseVersion || deleted) {
          setBehind({ deleted })
          void openRebaseRef.current('open')
        }
      })
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [ready, artifactId, pageId, baseVersion, api, locked])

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
        ? `Your unpublished changes now start from version ${saved.base_version}`
        : 'Your unpublished changes are updated. Keep editing, then publish.',
    )
  }

  const openedDoc = useRef<string | null>(null)
  useEffect(() => {
    if (embedded && editor && ready && openedDoc.current === null)
      openedDoc.current = JSON.stringify(editor.getJSON())
  }, [embedded, editor, ready])
  const reloadDraft = async (marks = true) => {
    const saver = saverRef.current
    if (!saver || !editor) return
    try {
      const fresh = await api.get(copy.id)
      if (fresh.revision <= saver.revision) return
      const source = prepare(fresh.markdown)
      if (source.refusal) {
        saver.resolve(fresh.revision)
        setRevision(fresh.revision)
        setRefusal(source.refusal)
        return
      }
      const draft: Draft = { markdown: fresh.markdown, title: fresh.title, mode: fresh.mode }
      const before = editor.state.doc
      applyDocument(draft, source)
      if (marks) changesRef.current(before)
      originalRef.current = fresh.markdown
      editedRef.current = false
      baselineRef.current = contentKey(editor)
      saver.resolve(fresh.revision, digest(draft))
      setRevision(fresh.revision)
      showStatus({ state: 'saved' })
      await clearLocal(key).catch(() => undefined)
    } catch (error) {
      toast.error(readableError(error, `Could not load ${brand}’s changes. Reload the page.`))
    }
  }

  const conflict = status.state === 'conflict'
  agnesLink.current = {
    flush: async () => {
      const saver = saverRef.current
      if (!saver || !ready || recovery !== null || conflict || locked) return false
      return (await saver.flush()) === 'saved'
    },
    reload: async (marks) => {
      await reloadDraft(marks)
      if (editor && !editor.isDestroyed) openedDoc.current = JSON.stringify(editor.getJSON())
    },
    revision: () => saverRef.current?.revision ?? revision,
  }
  const lockedReason = !ready
    ? 'The editor is still loading.'
    : conflict
      ? 'Someone else changed this page. Resolve the conflict first.'
      : held
        ? holdWords(brand)
        : locked
          ? 'This page is read-only.'
          : switchBusy
            ? 'Another page is opening.'
            : handingOff
              ? 'Opening the published page…'
              : undefined

  useEffect(() => {
    if (!conflict) setConflictHidden(false)
    else invalidate()
  }, [conflict, invalidate])

  useEffect(() => {
    editor?.setEditable(ready && !conflict && !frozen)
  }, [editor, ready, conflict, frozen])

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

  const discardText = copy.parent_working_copy_id
    ? 'This draft page is deleted. The rest of the document is not affected.'
    : `${host?.changes ? `${host.changes} will be lost. ` : ''}${discardBody(draftList.length)}`

  const discard = useMutation({
    mutationFn: async () => {
      await api.remove(copy.id)
      await clearLocal(key).catch(() => undefined)
      saverRef.current?.dispose()
      leavingRef.current = true
      statusRef.current = { state: 'saved' }
      await queryClient.invalidateQueries({ queryKey: KEYS.mine })
      if (embedded) {
        if (artifactId)
          await queryClient.invalidateQueries({ queryKey: workingCopyKey(artifactId) })
        hostRef.current?.onLeave?.('discarded')
        return
      }
      if (copy.parent_working_copy_id) {
        await navigate({
          to: '/artifacts/edit/$working_copy_id',
          params: { working_copy_id: copy.parent_working_copy_id },
        })
        return
      }
      leave()
    },
    meta: { success: 'Unpublished changes discarded.', errorShownInline: true },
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
        search: {
          ...(spaceSearch.space ? spaceSearch : {}),
          ...(pageId ? { page: pageId } : {}),
        },
        viewTransition: true,
      } as never)
    else void navigate({ to: '/artifacts' })
  }

  const readiness: EditorReadiness =
    recovery !== null || !ready
      ? 'recovering'
      : frozen
        ? 'locked'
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
        if (!embedded) writePanel(panelKey, { open: true, tab })
        else if (tab === 'comments') hostRef.current?.onComments?.()
        else hostRef.current?.onAgnes?.(null, null)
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
      agnes: hostAgnes
        ? {
            brand,
            busy: agnesBusy,
            ask: (question, about) => hostRef.current?.onAgnes?.(question, about),
            open: (about) => hostRef.current?.onAgnes?.(null, about),
          }
        : agnesPanelOn
          ? {
              brand,
              busy: agnesBusy,
              ask: (question, about) => {
                writePanel(panelKey, { open: true, tab: ASSISTANT_TAB })
                void agnesRef.current.send(question, about)
              },
              open: (about) => {
                writePanel(panelKey, { open: true, tab: ASSISTANT_TAB })
                agnesRef.current.open(about)
              },
            }
          : undefined,
    }
  }, [
    editor,
    api,
    copy.id,
    artifactId,
    readiness,
    generation,
    frontMatter,
    panelKey,
    agnesPanelOn,
    agnesBusy,
    brand,
    embedded,
    hostAgnes,
  ])

  const commentPages = useMemo(
    () =>
      Object.fromEntries(
        liveSubpages(pagesQuery.data?.rows ?? []).map((p) => [p.id, p.title || 'Untitled page']),
      ),
    [pagesQuery.data],
  )
  const openPageRef = useRef<(target: string | null) => void>(() => undefined)
  const openCommentPage = useCallback((target: string | null) => openPageRef.current(target), [])
  const comments = useEditorComments({
    client,
    artifactId,
    editor,
    baseVersion,
    context: slotContext,
    onShown: closeOnNarrow,
    pages: commentPages,
    pageId,
    onOpenPage: artifactId ? openCommentPage : undefined,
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
      if (embedded) hostRef.current?.onComments?.()
      else setPanel(true, 'comments')
    },
    resolve: (id) => {
      resolveOnPublish.current.add(id)
    },
  }
  openPageRef.current = (target) => {
    if (artifactId && target !== pageId) void openDraft(artifactId, target)
  }
  const commentsTab: PanelTab | null =
    artifactId && editor
      ? {
          value: 'comments',
          label: 'Comments',
          title: 'Comments',
          body: (
            <EditorComments
              ctx={comments.ctx}
              state={comments.state}
              version={baseVersion}
              page={
                pageId
                  ? { id: pageId, title: commentPages[pageId] ?? title, version: baseVersion }
                  : null
              }
            />
          ),
        }
      : null
  const assistantTab = useAssistantTab(slotContext, agnes)
  const pagesOff = errorCode(pagesQuery.error) === PAGES_OFF
  const documentRootId = copy.parent_working_copy_id ?? copy.id
  const rows = draftRows(draftList, { id: copy.id, title })
  const titles = Object.fromEntries(rows.map((row) => [row.id, row.title]))
  const targets = linkTargets({
    pages: pagesQuery.data?.rows,
    drafts: draftList,
    current: { id: copy.id, title },
  })
  const targetsKey = JSON.stringify(targets)
  linkTargetsRef.current = targets
  useEffect(() => {
    if (editor && !editor.isDestroyed) {
      editor.view.dispatch(editor.state.tr.setMeta(PAGE_LINK_REFRESH, targetsKey))
    }
  }, [editor, targetsKey])
  const documentPagesTab: PanelTab | null =
    artifactId === null && pageId === null
      ? {
          value: 'pages',
          label: 'Pages',
          title: 'Pages',
          body: (
            <DraftPagesPanel
              api={api}
              rootId={documentRootId}
              currentId={copy.id}
              rows={rows}
              busy={switchBusy}
              beforeCreate={settle}
              onRefresh={refreshDrafts}
              onCreated={async (made) => {
                addCreated(made)
                return openCopy(made.id)
              }}
              onOpen={(id) => void openCopy(id)}
            />
          ),
        }
      : null
  const draftsOnlyTab: PanelTab | null =
    artifactId !== null && pagesOff && rows.length > 0
      ? {
          value: 'pages',
          label: 'Pages',
          title: 'Pages',
          body: (
            <div className="tw:flex tw:flex-col tw:gap-2">
              <Note tone="warn">
                Pages are turned off, so these draft pages cannot be published. You can still open
                them or discard them with the document.
              </Note>
              <DraftPageRows
                rows={rows}
                currentId={copy.id}
                busy={switchBusy}
                heading="Not published yet"
                onOpen={(id) => void openCopy(id)}
              />
            </div>
          ),
        }
      : null
  const pagesTab: PanelTab | null =
    documentPagesTab ??
    (artifactId && !pagesOff
      ? {
          value: 'pages',
          label: 'Pages',
          title: 'Pages',
          body: pagesQuery.isSuccess ? (
            <PageNavigator
              api={api}
              artifactId={artifactId}
              currentPageId={pageId}
              pages={pagesQuery.data.rows}
              drafts={draftsQuery.data}
              locked={locked}
              treeEnabled={bootstrap.artifacts?.confluence_import_enabled === true}
              busy={switchBusy}
              refreshPages={refreshPages}
              onOpen={(next) => openDraft(artifactId, next)}
              onCreated={completeCreation}
              extra={
                rows.length > 0 ? (
                  <DraftPageRows
                    rows={rows}
                    currentId={copy.id}
                    busy={switchBusy}
                    heading="Not published yet"
                    onOpen={(id) => void openCopy(id)}
                  />
                ) : undefined
              }
            />
          ) : pagesQuery.isError ? (
            <StateView
              state="failed"
              message="The pages of this artifact did not load."
              action={
                <Button type="button" variant="secondary" onClick={() => void pagesQuery.refetch()}>
                  Try again
                </Button>
              }
            />
          ) : (
            <StateView state="loading" message="Loading pages" />
          ),
        }
      : draftsOnlyTab)
  const spaceTab: PanelTab | null =
    artifactId && pagesQuery.isSuccess && (hasSpaceContext(space) || space.failed)
      ? {
          value: 'space',
          label: 'Space',
          title: 'Space',
          body: space.failed ? (
            <StateView
              state="failed"
              message="The space details did not load."
              action={
                <Button type="button" variant="secondary" onClick={space.retry}>
                  Try again
                </Button>
              }
            />
          ) : (
            <SpaceContext
              members={space.members}
              memberships={space.memberships}
              busy={switchBusy}
              onEdit={(memberId) => openDraft(memberId, null)}
            />
          ),
        }
      : null
  const tabs = [
    commentsTab,
    contentsAvailable ? null : pagesTab,
    contentsAvailable && place.spacesOn ? null : spaceTab,
    assistantTab,
  ].filter((tab): tab is PanelTab => tab !== null)
  const shownTab = tabs.find((tab) => tab.value === activeTab)?.value ?? tabs[0]?.value ?? activeTab
  const threadData = comments.state.query.data
  const commentsShown = embedded
    ? host?.commentsOpen === true
    : panelOpen && shownTab === 'comments'
  useFocusBackToAgnes(!embedded && panelOpen && shownTab === ASSISTANT_TAB, !embedded && !panelOpen)
  const activeThread = comments.state.active
  useEffect(() => {
    if (!editor || editor.isDestroyed) return
    const storage = editor.storage as unknown as {
      commentMarks?: { onOpen: ((id: string) => void) | null }
    }
    if (storage.commentMarks) storage.commentMarks.onOpen = (id) => commentLinkRef.current?.show(id)
    const marks = commentsShown
      ? (threadData?.data ?? []).flatMap((thread) => {
          if (thread.status !== 'open' || threadPage(thread) !== pageId) return []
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
  }, [editor, commentsShown, threadData, activeThread, generation, revision, pageId])

  const linkInitial = (editor?.getAttributes('link').href as string | undefined) ?? ''
  const linkEmbed = editor?.getAttributes('link').embed === true

  const [renaming, setRenaming] = useState(false)
  const commentsSlot = useMemo(() => slotStore(), [])
  const classicSlot = useMemo(() => slotStore(), [])
  const commentsNode = commentsTab?.body ?? null
  const classicNode =
    embedded && assistantSettings.enabled && slotContext ? (
      <ClassicAssistant context={slotContext} />
    ) : null
  useEffect(() => {
    if (!embedded) return
    commentsSlot.set(commentsNode)
    classicSlot.set(classicNode)
  })
  const shownStatus: SaveStatus = held
    ? { state: 'unsaved', message: holdWords(brand) }
    : status.state === 'failed' && status.message === UNSAVEABLE
      ? { state: 'failed' }
      : status
  const otherMode: EditorMode = mode === 'slides' ? 'document' : 'slides'
  const undoReason = lockedReason ?? (history.canUndo ? undefined : 'Nothing to undo.')
  const redoReason = lockedReason ?? (history.canRedo ? undefined : 'Nothing to redo.')
  const readOnly = frozen ? 'This page is read-only.' : undefined
  const actions = useRef({
    undo: () => undefined as unknown,
    redo: () => undefined as unknown,
    preview: () => undefined as unknown,
    mode: (_next: EditorMode) => undefined as unknown,
    publish: () => undefined as unknown,
    discard: () => undefined as unknown,
    rebase: () => undefined as unknown,
  })
  actions.current = {
    undo: () => editor?.chain().focus().undo().run(),
    redo: () => editor?.chain().focus().redo().run(),
    preview: () => void withSettled('preview'),
    mode: changeMode,
    publish: () => void openDialogFresh('publish'),
    discard: () => void openDialogFresh('discard'),
    rebase: () => void openRebase('open'),
  }
  const menu: OverflowMenuItem[] = [
    {
      label: 'Undo',
      onSelect: () => actions.current.undo(),
      disabled: !!undoReason,
      disabledReason: undoReason,
    },
    {
      label: 'Redo',
      onSelect: () => actions.current.redo(),
      disabled: !!redoReason,
      disabledReason: redoReason,
    },
    {
      label: 'Rename',
      onSelect: () => setRenaming(true),
      disabled: frozen,
      disabledReason: readOnly,
      separator: true,
    },
    {
      label: 'Preview',
      onSelect: () => actions.current.preview(),
      disabled: busy || !ready,
      disabledReason: busy ? 'Wait until saving finishes.' : 'The page is still loading.',
    },
    {
      label: otherMode === 'slides' ? 'Show as slides' : 'Show as a document',
      onSelect: () => actions.current.mode(otherMode),
      disabled: frozen,
      disabledReason: readOnly,
    },
    ...(slotContext ? [{ label: 'Page style…', onSelect: () => setPageOpen(true) }] : []),
    {
      label: 'Download as Markdown',
      onSelect: () => downloadMarkdown(titleRef.current, read().markdown),
      separator: true,
    },
  ]
  const handleRef = useRef<EditorHandle | null>(null)
  handleRef.current = {
    status: shownStatus,
    revision: () => agnesLink.current.revision(),
    flush: () => agnesLink.current.flush(),
    reload: (marks) => agnesLink.current.reload(marks),
    publish: () => actions.current.publish(),
    discard: () => actions.current.discard(),
    rebase: () => actions.current.rebase(),
    commentsBody: <SlotView store={commentsSlot} />,
    classicBody: classicNode ? <SlotView store={classicSlot} /> : null,
    menu,
  }
  const handleKey = JSON.stringify([
    shownStatus,
    classicNode !== null,
    menu.map((item) => [item.label, item.disabled ?? false, item.disabledReason ?? null]),
  ])
  useEffect(() => {
    if (!embedded || refusal) return
    hostRef.current?.onHandle(handleRef.current)
  }, [embedded, refusal, handleKey])
  useEffect(() => {
    if (!embedded) return
    return () => hostRef.current?.onHandle(null)
  }, [embedded])
  useEffect(() => {
    if (embedded && refusal) hostRef.current?.onLeave?.('fallback')
  }, [embedded, refusal])
  const caretPlaced = useRef(false)
  useEffect(() => {
    if ((!caret && !embedded) || caretPlaced.current || !editor || !ready || frozen || conflict)
      return
    caretPlaced.current = true
    const scroller = scrollerRef.current
    if (scroller && caret?.scrollTop !== undefined) scroller.scrollTop = caret.scrollTop
    const range = caret?.format ? locateQuote(editor.state.doc, caret) : null
    if (range && caret?.format === 'select') {
      editor.chain().setTextSelection(range).focus(undefined, { scrollIntoView: false }).run()
      return
    }
    if (range && caret?.format) {
      const chain = editor
        .chain()
        .setTextSelection(range)
        .focus(undefined, { scrollIntoView: false })
      void (caret.format === 'bold' ? chain.setBold() : chain.setItalic()).run()
      return
    }
    const at = caret ? caretAt(editor.state.doc, caret) : null
    if (at === null) editor.commands.focus('start', { scrollIntoView: false })
    else editor.chain().setTextSelection(at).focus(undefined, { scrollIntoView: false }).run()
    if (at !== null && caret?.key) editor.commands.insertContent(caret.key)
  }, [caret, editor, ready, frozen, conflict, embedded])
  const exitRef = useRef(async () => undefined as void)
  exitRef.current = async () => {
    if (!embedded || held || dialog !== null || renaming || pageOpen) return
    if (!(await agnesLink.current.flush())) return
    hostRef.current?.onExit?.(scrollerRef.current?.scrollTop ?? 0)
  }
  const outsideText = (target: EventTarget | null) =>
    target instanceof Element &&
    !target.closest(
      'button, a, input, textarea, select, label, [role="toolbar"], [role="menu"], [role="dialog"], [contenteditable], .ProseMirror',
    )

  if (refusal) {
    return embedded ? null : <RefusedView copy={copy} reason={refusal} />
  }

  return (
    <div
      ref={rootRef}
      className="artifact-editor"
      style={{
        position: 'relative',
        display: 'flex',
        flexDirection: 'column',
        minHeight: 0,
        minWidth: 0,
        flex: embedded ? '1 1 auto' : undefined,
        height: embedded ? undefined : (height ?? '100dvh'),
      }}
      onKeyDownCapture={
        embedded
          ? (event) => {
              if (!editor || !editor.view.dom.contains(event.target as Node)) return
              if (slashMatch(editor.state)) return
              if (event.key === 'Escape') {
                const opened = openedDoc.current
                if (opened !== null && JSON.stringify(editor.getJSON()) !== opened) {
                  editor.commands.setContent(JSON.parse(opened), { emitUpdate: true })
                  toast.info('Edit cancelled.')
                }
                void exitRef.current()
                return
              }
              if (
                event.key === 'Enter' &&
                event.shiftKey &&
                !event.altKey &&
                !event.metaKey &&
                !event.ctrlKey &&
                !event.nativeEvent.isComposing &&
                !editor.isActive('codeBlock')
              ) {
                event.preventDefault()
                event.stopPropagation()
                editor.commands.first(({ commands }) => [
                  () => commands.splitListItem('listItem'),
                  () => commands.splitBlock(),
                ])
                return
              }
              if (
                event.key === 'Enter' &&
                !event.shiftKey &&
                !event.altKey &&
                !event.metaKey &&
                !event.ctrlKey &&
                !event.nativeEvent.isComposing &&
                !editor.isActive('codeBlock') &&
                !atListItemEnd(editor)
              ) {
                event.preventDefault()
                event.stopPropagation()
                void exitRef.current()
              }
            }
          : undefined
      }
    >
      {!embedded && (
        <TopBar
          title={title}
          onTitle={onTitle}
          status={shownStatus}
          mode={mode}
          onMode={changeMode}
          busy={busy || switchBusy || !ready || frozen}
          locked={frozen}
          panels={panelToggles({
            tabs,
            open: panelOpen,
            active: shownTab,
            openCount: comments.state.counts?.open,
            pageCount: rows.length,
            onShow: (value) => {
              if (narrow) setContentsChoice(false)
              setPanel(true, value)
            },
            onClose: () => setPanel(false, shownTab),
          })}
          backLabel={artifactId ? 'Back to the artifact' : 'Back to Artifacts'}
          leading={
            contentsAvailable
              ? {
                  open: contentsOpen,
                  label: 'Contents',
                  onToggle: () => setContentsOpen(!contentsOpen),
                }
              : undefined
          }
          crumbs={
            artifactId && !place.trail.pending
              ? [
                  ...place.trail.crumbs,
                  ...(pageId && place.artifact
                    ? [
                        {
                          label: place.artifact.title || 'Untitled artifact',
                          href: viewerHref(artifactId, spaceSearch),
                        },
                      ]
                    : []),
                ]
              : undefined
          }
          editingVersion={publishedRevision === revision ? null : baseVersion}
          publishedAs={
            publishedRevision !== null && publishedRevision === revision ? baseVersion : null
          }
          onBack={leave}
          onPreview={() => void withSettled('preview')}
          onPublish={() => void openDialogFresh('publish')}
          onDownload={() => downloadMarkdown(titleRef.current, read().markdown)}
          onDiscard={() => void openDialogFresh('discard')}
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
          share={
            artifactView.data && canShare ? (
              <ShareButton
                artifact={artifactView.data}
                publicLinks={bootstrap.artifacts?.public_links !== false}
                instanceName={bootstrap.instance.name}
                onClick={() => setArtifactPanel({ kind: 'share' })}
              />
            ) : undefined
          }
          renameSignal={renameSignal}
          onShare={artifactId && canShare ? () => setArtifactPanel({ kind: 'share' }) : undefined}
          onSettings={
            artifactId
              ? () => setArtifactPanel({ kind: 'settings', target: 'pd-sheet' })
              : undefined
          }
        />
      )}
      {artifactId && artifactPanel && (
        <Suspense fallback={null}>
          <ArtifactPanels
            client={client}
            artifactId={artifactId}
            title={title}
            me={userId}
            ownerName={artifactView.data?.viewer?.owner_name ?? ''}
            canManage={canShare}
            onRename={() => {
              setArtifactPanel(null)
              setRenameSignal((n) => n + 1)
            }}
            open={artifactPanel}
            onOpen={setArtifactPanel}
          />
        </Suspense>
      )}
      {slotContext && (phoneBar || embedded) && (
        <PageButton context={slotContext} anchored open={pageOpen} onOpenChange={setPageOpen} />
      )}
      {newBuild && !handingOff && (
        <div style={{ padding: '8px 16px' }}>
          <Note
            tone="neutral"
            action={{
              label: 'Reload',
              onClick: () => void leaveTo(`/artifacts/edit/${encodeURIComponent(copy.id)}`),
            }}
          >
            A new version of {fullBrand} is available — reload when convenient.
          </Note>
        </div>
      )}
      {handingOff && (
        <div style={{ padding: '8px 16px' }}>
          {handoffStuck ? (
            <Note
              tone="warn"
              action={{ label: 'Reload', onClick: () => void leaveTo(handoffUrl.current) }}
            >
              Still reloading the page. Editing stays locked until it loads.
            </Note>
          ) : (
            <Note tone="neutral">Reloading the page…</Note>
          )}
        </div>
      )}
      {freshProblem && (
        <div style={{ padding: '8px 16px' }}>
          <Note
            tone="warn"
            heading="Could not check the document"
            action={{ label: 'Try again', onClick: () => void openDialogFresh(freshProblem) }}
            onDismiss={() => setFreshProblem(null)}
          >
            Its pages could not be refreshed, so nothing was opened. Check the connection and try
            again.
          </Note>
        </div>
      )}
      {copy.parent_working_copy_id && (
        <div style={{ padding: '8px 16px' }}>
          <Note tone="neutral">
            Draft page of “{copy.parent_title || 'Untitled document'}”. It is published together
            with the document.
          </Note>
        </div>
      )}
      {lockReason && (
        <div style={{ padding: '8px 16px' }}>
          <Note
            tone="warn"
            heading="This page is read-only"
            action={{ label: 'Check again', onClick: () => void checkAgain() }}
          >
            {lockReason}
          </Note>
        </div>
      )}
      {receipt && (
        <div style={{ padding: '8px 16px' }}>
          <Note
            tone="neutral"
            heading={`“${receipt.title}” was created and published`}
            actions={[{ label: 'Open it again', onClick: () => void completeCreation(receipt) }]}
            onDismiss={() => setReceipt(null)}
          >
            {receipt.message
              ? `Its draft did not open: ${receipt.message} The page is not created a second time.`
              : 'Opening its draft.'}
          </Note>
        </div>
      )}
      {showsIndexNote({
        pageId,
        readerOn,
        isSpace: space.members !== null,
        homeMode: space.homeMode,
      }) && (
        <div style={{ padding: '8px 16px' }}>
          <Note tone="neutral">
            Readers see the generated index of this space instead of this text.
          </Note>
        </div>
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
          gridTemplateColumns: [
            contentsOpen && !narrow ? '280px' : null,
            'minmax(0, 1fr)',
            panelOpen && tabs.length > 0 && !narrow ? '400px' : null,
          ]
            .filter(Boolean)
            .join(' '),
        }}
      >
        {contentsOpen && artifactId && (
          <EditorContents
            place={place}
            artifactId={artifactId}
            pageId={pageId}
            pages={pagesQuery.data?.rows ?? []}
            changed={changedQuery.data}
            currentDirty={
              (revision > 1 || status.state !== 'saved') && publishedRevision !== revision
            }
            treeEnabled={bootstrap.artifacts?.confluence_import_enabled === true}
            busy={switchBusy}
            onOpen={(next) => openDraft(artifactId, next)}
            onNavigate={(href) => void navigate({ href })}
            onClose={() => setContentsOpen(false)}
            tools={(moving, setMoving) =>
              pagesQuery.isError ? (
                <StateView
                  state="failed"
                  message="The pages of this artifact did not load."
                  action={
                    <Button
                      type="button"
                      variant="secondary"
                      onClick={() => void pagesQuery.refetch()}
                    >
                      Try again
                    </Button>
                  }
                />
              ) : pagesQuery.isSuccess ? (
                <PageNavigator
                  listless
                  newLabel={
                    place.trail.steps.length > 0 && place.artifact?.title
                      ? `New page in ${place.artifact.title}`
                      : 'New page'
                  }
                  api={api}
                  artifactId={artifactId}
                  currentPageId={pageId}
                  pages={pagesQuery.data.rows}
                  drafts={draftsQuery.data}
                  locked={locked}
                  treeEnabled={bootstrap.artifacts?.confluence_import_enabled === true}
                  busy={switchBusy}
                  refreshPages={refreshPages}
                  onOpen={(next) => openDraft(artifactId, next)}
                  onCreated={completeCreation}
                  moving={moving}
                  onMovingChange={setMoving}
                  extra={
                    rows.length > 0 ? (
                      <DraftPageRows
                        rows={rows}
                        currentId={copy.id}
                        busy={switchBusy}
                        heading="Not published yet"
                        onOpen={(id) => void openCopy(id)}
                      />
                    ) : undefined
                  }
                />
              ) : null
            }
          />
        )}
        {
          <div
            ref={scrollerRef}
            style={{
              overflowY: 'auto',
              minHeight: 0,
              viewTransitionName: embedded ? undefined : 'artifact-page',
            }}
            onPointerDown={
              embedded
                ? (event) => {
                    if (event.button === 0 && outsideText(event.target)) void exitRef.current()
                  }
                : undefined
            }
          >
            <div className="tw:inline-block tw:min-h-full tw:w-full tw:align-top">
              <div style={surfaceStyle(frontMatter, embedded)}>
                {embedded && renaming && (
                  <div className="tw:mb-4">
                    <TextInput
                      aria-label="Title"
                      value={title}
                      placeholder="Untitled document"
                      autoComplete="off"
                      autoFocus
                      onValueChange={onTitle}
                      onBlur={() => {
                        if (title.trim()) setRenaming(false)
                      }}
                      onKeyDown={(event) => {
                        if ((event.key === 'Enter' || event.key === 'Escape') && title.trim()) {
                          event.preventDefault()
                          setRenaming(false)
                        }
                      }}
                    />
                  </div>
                )}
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
                {status.state === 'failed' && status.message === UNSAVEABLE && (
                  <div className="tw:mb-4">
                    <Note
                      tone="warn"
                      heading="Your last change can’t be saved"
                      action={{
                        label: 'Undo last change',
                        onClick: () => {
                          editor?.chain().focus().undo().run()
                          saverRef.current?.touch()
                        },
                      }}
                    >
                      Markdown has no way to store it exactly. Everything before it is saved. Until
                      you undo it, the rest stays only in this browser.
                    </Note>
                  </div>
                )}
                <div ref={coverRootRef} style={contentStyle(frontMatter)}>
                  <EditorContent editor={editor} />
                </div>
              </div>
            </div>
            {editor && changeCount > 0 && (
              <div className="agnes-change-pill">
                <ChangePill
                  shown={changesShown}
                  count={changeCount}
                  readers={baseVersion ?? 0}
                  liveData={false}
                  onToggle={() => {
                    if (changesShown) clearAgnesChanges(editor)
                    setChangesShown(!changesShown || !baseDoc)
                  }}
                  onStep={(dir) => stepAgnesChange(editor, dir)}
                />
              </div>
            )}
          </div>
        }
        {panelOpen && tabs.length > 0 && narrow && (
          <EditorSidePanel
            tabs={tabs}
            active={shownTab}
            onClose={() => setPanel(false, shownTab)}
          />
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
            <EditorSidePanel
              tabs={tabs}
              active={shownTab}
              onClose={() => setPanel(false, shownTab)}
            />
          </div>
        )}
      </div>
      {editor && (
        <>
          <SlashCommands
            editor={editor}
            mode={mode}
            lockedReason={lockedReason}
            media={readerOn && artifactId !== null && !assetsOffRef.current}
            onImage={() => setDialog('image')}
            onFormula={(kind) => {
              setFormula({ kind, target: null })
              setDialog('formula')
            }}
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
          onFormula={
            lockedReason
              ? undefined
              : (seed) => {
                  setFormula({ kind: 'inline', target: null, seed })
                  setDialog('formula')
                }
          }
          extra={
            slotContext && (!embedded || hostAgnes)
              ? (open) => <AssistantBubbleAction context={slotContext} onOpen={open} />
              : undefined
          }
          tail={
            embedded && host?.onComments ? (
              <Button
                variant="invisible"
                size="small"
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => {
                  const passage = passageOf(editor)
                  if (!passage) return
                  if (baseDoc && !publishedHas(baseDoc, passage.exact)) {
                    toast.info(
                      'Readers don’t have this text yet, so a comment can’t point at it. Publish first, or comment on the whole page.',
                    )
                    return
                  }
                  comments.state.setPassage(passage)
                  hostRef.current?.onComments?.()
                }}
              >
                Comment
              </Button>
            ) : undefined
          }
          agnesRow={
            slotContext && (!embedded || hostAgnes)
              ? (back) => <AssistantBubbleRow context={slotContext} onBack={back} />
              : undefined
          }
        />
      )}

      {dialog === 'link' && editor && (
        <LinkDialog
          initial={linkInitial}
          initialEmbed={linkEmbed}
          targets={targets}
          onClose={() => setDialog(null)}
          onApply={(href, label, embed) => {
            applyLink(editor, href, label, embed)
            setDialog(null)
          }}
          onRemove={() => {
            editor.chain().focus().extendMarkRange('link').unsetLink().run()
            setDialog(null)
          }}
        />
      )}
      {dialog === 'formula' && editor && (
        <FormulaDialog
          initial={formula.target?.raw ?? formula.seed ?? ''}
          kind={formula.kind}
          insideTable={
            formula.target
              ? insideTableAt(editor.state.doc, formula.target.pos)
              : editor.isActive('table')
          }
          insideOrdered={insideOrderedAt(
            editor.state.doc,
            formula.target ? formula.target.pos : editor.state.selection.from,
          )}
          onClose={() => setDialog(null)}
          onApply={(raw) => {
            const target = formula.target
            if (target) {
              editor
                .chain()
                .focus()
                .command(({ tr }) => {
                  tr.setNodeMarkup(target.pos, undefined, { raw })
                  return true
                })
                .run()
            } else {
              editor
                .chain()
                .focus()
                .insertContent({
                  type: formula.kind === 'block' ? 'mathBlock' : 'mathInline',
                  attrs: { raw },
                })
                .run()
            }
            setDialog(null)
          }}
          onRemove={
            formula.target
              ? () => {
                  const target = formula.target
                  const node = target ? editor.state.doc.nodeAt(target.pos) : null
                  if (target && node)
                    editor
                      .chain()
                      .focus()
                      .deleteRange({ from: target.pos, to: target.pos + node.nodeSize })
                      .run()
                  setDialog(null)
                }
              : null
          }
        />
      )}
      {dialog === 'image' && editor && (
        <ImageDialog
          media={readerOn && artifactId !== null && !assetsOffRef.current}
          onClose={() => setDialog(null)}
          onAdd={(file, alt) => {
            setDialog(null)
            void addFiles([file], alt)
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
            pageId,
            baseVersion,
            revision: saverRef.current?.revision ?? revision,
            publishedRevision,
            parentId: copy.parent_working_copy_id ?? null,
            pendingPages: draftList.length,
          }}
          pageTitles={titles}
          onOpenPage={(id) => {
            setDialog(null)
            void openCopy(id)
          }}
          onPublished={(result) => {
            publishMemo.current = {
              summary: '',
              keywords: '',
              summaryTouched: false,
              keywordsTouched: false,
            }
            const action = receiptForOpenCopy(copy, result)
            void saverRef.current?.flush()
            if (editor && !editor.isDestroyed) openedDoc.current = JSON.stringify(editor.getJSON())
            carryPanel(panelKey, result.artifact_id)
            if (action.kind === 'apply') {
              setPublishedRevision(saverRef.current?.revision ?? revision)
              setArtifactId(action.artifactId)
              setBaseVersion(action.version)
              if ((result.pages?.length ?? 0) > 0) reloadAfterRef.current = true
              for (const id of resolveOnPublish.current) {
                const thread = threadsShown.find((t) => t.id === id)
                if (!thread) continue
                comments.state.status.mutate({
                  thread,
                  body: { status: 'addressed', addressed_in_version: action.version },
                  done: 'Comment resolved',
                })
              }
              resolveOnPublish.current.clear()
            } else {
              reloadAfterRef.current = true
            }
            void queryClient.invalidateQueries({ queryKey: KEYS.mine })
            void queryClient.invalidateQueries({ queryKey: KEYS.pages(result.artifact_id) })
            void queryClient.invalidateQueries({
              queryKey: DETAIL_KEYS.contentsPages(result.artifact_id),
            })
            if (assistantTab) refreshAssistantChat(slotContext)
            void queryClient.invalidateQueries({
              queryKey: workingCopyKey(result.artifact_id),
            })
            if (embedded)
              hostRef.current?.onPublished?.(action.kind === 'apply' ? action.version : null)
          }}
          onKeepEditing={() => {
            setDialog(null)
            const reload = reloadAfterRef.current
            reloadAfterRef.current = false
            void (async () => {
              if (reload) {
                await refreshDrafts()
                if (await leaveIfIdentityChanged()) return
              }
              await saverRef.current?.flush()
            })()
          }}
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
          pageId={pageId}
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
        body={discardText}
        confirmLabel="Discard"
        busyLabel="Discarding…"
        busy={discard.isPending}
        error={discard.isError ? readableError(discard.error, 'Could not discard it') : undefined}
        onCancel={() => setDialog(null)}
        onConfirm={() => discard.mutate()}
      />
      {unsavedAsk && (
        <DialogShell
          open
          title={
            unsavedAsk.kind === 'publish'
              ? 'Publish without your last change?'
              : 'Switch without your last change?'
          }
          body={`Your last change can’t be saved, so it ${unsavedAsk.kind === 'publish' ? 'won’t be published' : 'will be lost if you switch'}${unsavedAsk.quote ? `: “${unsavedAsk.quote}”` : '.'}`}
          onDismiss={() => setUnsavedAsk(null)}
          actions={
            <>
              <Button type="button" variant="invisible" onClick={() => setUnsavedAsk(null)}>
                Cancel
              </Button>
              <Button
                type="button"
                variant="secondary"
                onClick={() => {
                  setUnsavedAsk(null)
                  editor?.chain().focus().undo().run()
                  saverRef.current?.touch()
                }}
              >
                Undo last change
              </Button>
              <Button
                type="button"
                variant="primary"
                onClick={() => {
                  const go = unsavedAsk.go
                  setUnsavedAsk(null)
                  go()
                }}
              >
                {unsavedAsk.kind === 'publish' ? 'Publish without it' : 'Switch without it'}
              </Button>
            </>
          }
        />
      )}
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
