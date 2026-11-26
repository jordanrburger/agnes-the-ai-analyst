import { Button } from '@keboola/design'
import type { IronCalcHandle } from '@ironcalc/workbook'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { humanError } from '../../api/errorMessages'
import { abilities } from '../artifact-detail/actions'
import {
  artifactDetailApi,
  type ArtifactDetail,
  type ArtifactDetailApi,
  type PageContext,
} from '../artifact-detail/api'
import { useViewportRest } from '../artifact-editor/useViewportRest'
import { AppLink, Note, StateView, byUrgency, type NoteItem } from '../../patterns'
import { useMotionEnv } from '../../patterns/motion'
import { draftXlsxUrl, sheetApi, type SheetApi } from './api'
import { ImportSheetDialog, PublishSheetDialog, ResetSheetDialog } from './SheetDialogs'
import { contentKind, sheetEditState, sheetEditors } from './sheetArtifact'
import { NOTICES, SheetSync, refreshInPlace, settleWithin } from './sheetSync'
import { SheetTopBar } from './SheetTopBar'
import { CUT_LINK_HINT } from '../artifact-access/cutLink'

type Engine = typeof import('./engine')

export interface SheetSettings {
  sheets?: boolean
  sheet_engine_version?: string | null
}

const LEAVE_WAIT_MS = 5000

const artifactPath = (artifactId: string) => `/artifacts/${encodeURIComponent(artifactId)}`

function fileStem(title: string): string {
  return (title.trim() || 'sheet').replace(/[^\w.-]+/g, '-').replace(/^-+|-+$/g, '') || 'sheet'
}

function downloadFile(href: string, name: string): void {
  const link = document.createElement('a')
  link.href = href
  link.download = name
  document.body.appendChild(link)
  link.click()
  link.remove()
}

function useEngine(enabled: boolean) {
  const [engine, setEngine] = useState<Engine | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!enabled) return
    let live = true
    setError(null)
    import('./engine')
      .then(async (module) => {
        await module.startEngine()
        if (live) setEngine(module)
      })
      .catch((failure: unknown) => {
        if (live) setError(failure)
      })
    return () => {
      live = false
    }
  }, [enabled, attempt])
  return { engine, error, retry: () => setAttempt((count) => count + 1) }
}

function BackButton({ artifactId, label }: { artifactId: string; label: string }) {
  return (
    <Button asChild variant="secondary">
      <AppLink href={artifactPath(artifactId)}>{label}</AppLink>
    </Button>
  )
}

export function SheetEditorPage({
  client,
  csrfToken,
  artifactId,
  settings,
}: {
  client: ApiClient
  csrfToken: string
  artifactId: string
  settings: SheetSettings
}) {
  const detail = useMemo(() => artifactDetailApi(client), [client])
  const sheets = useMemo(() => sheetApi(csrfToken), [csrfToken])
  const record = useQuery({
    queryKey: ['artifact-sheet', artifactId, 'record'],
    queryFn: async () => {
      const [artifact, context] = await Promise.all([
        detail.detail(artifactId),
        detail.context(artifactId),
      ])
      return { artifact, context }
    },
    retry: false,
    refetchOnWindowFocus: false,
  })
  const kind = contentKind(record.data?.artifact)
  const allowed =
    record.data !== undefined &&
    (kind === null || kind === 'sheet') &&
    abilities(record.data.artifact, record.data.context).manage
  const engine = useEngine(allowed)

  if (record.isPending) return <StateView state="loading" message="Opening the sheet" />
  if (record.isError) {
    const missing = record.error instanceof ApiError && record.error.status === 404
    return (
      <StateView
        state={missing ? 'not_found' : 'failed'}
        message={
          missing
            ? `This artifact does not exist, or you cannot see it. ${CUT_LINK_HINT}`
            : humanError(record.error)
        }
        action={
          missing ? (
            <Button asChild variant="secondary">
              <AppLink href="/artifacts">Back to artifacts</AppLink>
            </Button>
          ) : (
            <Button type="button" variant="secondary" onClick={() => void record.refetch()}>
              Try again
            </Button>
          )
        }
      />
    )
  }
  if (kind !== null && kind !== 'sheet') {
    return (
      <StateView
        state="not_found"
        message="This artifact is a document, not a sheet."
        action={<BackButton artifactId={artifactId} label="Open the artifact" />}
      />
    )
  }
  if (!allowed) {
    return (
      <StateView
        state="blocked"
        message="Only people who can edit this artifact see its sheet draft."
        action={<BackButton artifactId={artifactId} label="Open the published sheet" />}
      />
    )
  }
  if (engine.error) {
    return (
      <StateView
        state="failed"
        message="The sheet editor did not load. Check your connection and try again."
        action={
          <Button type="button" variant="secondary" onClick={engine.retry}>
            Try again
          </Button>
        }
      />
    )
  }
  if (!engine.engine) return <StateView state="loading" message="Opening the sheet editor" />
  return (
    <SheetWorkspace
      engine={engine.engine}
      sheets={sheets}
      detail={detail}
      artifactId={artifactId}
      artifact={record.data.artifact}
      context={record.data.context}
      settings={settings}
    />
  )
}

function SheetWorkspace({
  engine,
  sheets,
  detail,
  artifactId,
  artifact,
  context,
  settings,
}: {
  engine: Engine
  sheets: SheetApi
  detail: ArtifactDetailApi
  artifactId: string
  artifact: ArtifactDetail
  context: PageContext
  settings: SheetSettings
}) {
  const can = abilities(artifact, context)
  const switchedOff = settings.sheets !== true
  const access = sheetEditState({ entry: context.edit, trashed: can.trashed, switchedOff })
  const readOnly = access.readOnly
  const handle = useRef<IronCalcHandle | null>(null)
  const [sync] = useState(
    () =>
      new SheetSync({
        transport: {
          workbook: () => sheets.workbook(artifactId),
          apply: (body) => sheets.apply(artifactId, body),
          changes: (since, generation) => sheets.changes(artifactId, since, generation),
        },
        createModel: engine.modelFromBytes,
        engineVersion: engine.ENGINE_VERSION,
        expectedEngineVersion: settings.sheet_engine_version ?? null,
        readOnly,
        repaint: () => refreshInPlace(handle.current),
      }),
  )
  useEffect(() => {
    void sync.start()
    return () => sync.stop()
  }, [sync])
  useEffect(() => {
    if (readOnly) sync.setReadOnly(true)
  }, [sync, readOnly])
  const snap = useSyncExternalStore(sync.subscribe, sync.getSnapshot)
  useEffect(() => {
    const leave = (event: BeforeUnloadEvent) => {
      if (sync.unsaved()) event.preventDefault()
    }
    window.addEventListener('beforeunload', leave)
    return () => window.removeEventListener('beforeunload', leave)
  }, [sync])
  const { dark } = useMotionEnv()
  const rootRef = useRef<HTMLDivElement | null>(null)
  const height = useViewportRest(rootRef)
  const [dialog, setDialog] = useState<'publish' | 'import' | 'reset' | null>(null)
  const [unsavedDownload, setUnsavedDownload] = useState(false)
  const editors = useMemo(() => sheetEditors(context), [context])
  const title = artifact.title ?? ''
  const editable = !snap.readOnly && snap.block === null && snap.model !== null
  const saveFile = () => downloadFile(draftXlsxUrl(artifactId), `${fileStem(title)}.xlsx`)
  const download = () => {
    if (snap.model === null) {
      saveFile()
      return
    }
    void settleWithin(sync.settle(), LEAVE_WAIT_MS).then((settled) => {
      setUnsavedDownload(!settled)
      if (settled) saveFile()
    })
  }
  const back = () => {
    void settleWithin(sync.settle(), LEAVE_WAIT_MS).then(() =>
      window.location.assign(artifactPath(artifactId)),
    )
  }
  const notice = snap.notice
    ? snap.notice === 'refused'
      ? `${NOTICES.refused} ${humanError(snap.error)}`
      : NOTICES[snap.notice]
    : null
  const notices: NoteItem[] = []
  if (notice) {
    notices.push({
      id: 'sync',
      tone: 'warn',
      title: notice,
      onDismiss: () => sync.dismissNotice(),
    })
  }
  if (unsavedDownload) {
    notices.push({
      id: 'unsaved-download',
      tone: 'warn',
      title: 'Your latest edits are not saved yet',
      detail:
        'A download now would not include them. Wait until the sheet shows Saved, or download the last saved version.',
      action: {
        label: 'Download last saved version',
        onClick: () => {
          setUnsavedDownload(false)
          saveFile()
        },
      },
      onDismiss: () => setUnsavedDownload(false),
    })
  }
  if (access.reason && !snap.block) {
    notices.push({ id: 'read-only', tone: 'neutral', title: access.reason })
  }

  let body
  if (snap.block === 'engine') {
    body = (
      <StateView
        state="blocked"
        message="This sheet was saved by a different version of the sheet editor than this page has. Reload the page to continue. To keep a copy first, choose More → Download draft as xlsx at the top."
        action={
          <Button type="button" variant="primary" onClick={() => window.location.reload()}>
            Reload the page
          </Button>
        }
      />
    )
  } else if (snap.block === 'no_access') {
    body = (
      <StateView
        state="blocked"
        message="You can no longer edit this sheet. It may have been removed, or your access changed."
        action={<BackButton artifactId={artifactId} label="Open the artifact" />}
      />
    )
  } else if (!snap.model && (snap.state === 'failed' || snap.state === 'offline')) {
    body = (
      <StateView
        state="failed"
        message={humanError(snap.error)}
        action={
          <Button type="button" variant="secondary" onClick={() => void sync.retry()}>
            Try again
          </Button>
        }
      />
    )
  } else if (!snap.model) {
    body = <StateView state="loading" message="Opening the sheet" />
  } else {
    body = (
      <engine.SheetSurface
        key={snap.view}
        model={snap.model}
        canEdit={editable && !snap.reloading}
        dark={dark}
        handle={handle}
        onEdit={() => sync.markDirty()}
      />
    )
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
      <SheetTopBar
        title={title}
        state={snap.state}
        readOnly={snap.readOnly}
        editors={editors}
        accessHref={`${artifactPath(artifactId)}#pd-access`}
        onBack={back}
        onImport={editable ? () => setDialog('import') : null}
        onDownload={download}
        onReset={editable && can.manage ? () => setDialog('reset') : null}
        onPublish={editable ? () => setDialog('publish') : null}
      />
      {notices.length > 0 && (
        <Note
          role={notices.some((item) => item.tone !== 'neutral') ? 'alert' : 'status'}
          items={byUrgency(notices)}
        />
      )}
      {body}
      {dialog === 'publish' && (
        <PublishSheetDialog
          artifactId={artifactId}
          sync={sync}
          sheets={sheets}
          editors={editors}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === 'import' && (
        <ImportSheetDialog
          artifactId={artifactId}
          sync={sync}
          sheets={sheets}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === 'reset' && (
        <ResetSheetDialog
          artifactId={artifactId}
          sync={sync}
          sheets={sheets}
          detail={detail}
          onClose={() => setDialog(null)}
        />
      )}
    </div>
  )
}
