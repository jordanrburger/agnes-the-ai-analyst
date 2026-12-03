import { useQuery } from '@tanstack/react-query'
import { Button } from '@keboola/design'
import { ExternalLink } from '@keboola/design/icons'
import { useEffect, useMemo, useRef, useState, type MutableRefObject, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, Note, StateView, StatusMark, Timestamp, pluralize } from '../../patterns'
import type { AskContext } from '../../patterns/askContext'
import { SidePanel, type SidePanelTabs } from '../../patterns/SidePanel'
import { CopyFromLiveNote } from '../data-app-code/CopyFromLiveDialog'
import { CodeWorkspace } from '../data-app-code/CodeWorkspace'
import { FullScreenLink, viewParam } from '../data-app-code/FullScreenLink'
import { DraftJobs } from '../data-app-code/DraftJobs'
import { PublishControl } from '../data-app-code/PublishDialog'
import { TurnChangesNote } from '../data-app-code/TurnChangesNote'
import { type TurnChanges, useTurnChanges } from '../data-app-code/useTurnChanges'
import { useCodeSession } from '../data-app-code/useCodeSession'
import { dataAppDetailApi } from '../data-app-detail/api'
import { DETAIL_QUERY_KEY } from '../data-app-detail/keys'
import type { DataAppDetail } from '../data-app-detail/types'
import type { AppPreview, AppPreviewState } from './useAppPreview'
import { useBrand } from '../../brand'

export interface AppPaneHandle {
  hasUnsaved: () => boolean
  flush: () => Promise<boolean>
}

const RESTART_FIRST_CHECK_MS = 3000
const RESTART_POLL_MS = 2000
const RESTART_GIVE_UP_MS = 60000

function PreviewBody({
  preview,
  state,
  hold,
  restarting,
}: {
  preview: AppPreview
  state: AppPreviewState
  hold: boolean
  restarting: boolean
}) {
  if (state.error)
    return (
      <StateView
        state="empty"
        size="page"
        title="Can't show a preview here"
        message={state.error}
        action={
          state.href ? (
            <div className="tw:flex tw:flex-wrap tw:justify-center tw:gap-2">
              <Button
                variant="secondary"
                onClick={() => preview.open(state.slug, state.href ?? '')}
              >
                Try again
              </Button>
              <Button
                variant="primary"
                onClick={() => window.open(state.href ?? '', '_blank', 'noopener')}
              >
                Open in new tab
                <ExternalLink aria-hidden size={14} />
              </Button>
            </div>
          ) : undefined
        }
      />
    )
  if (restarting) return <StateView state="loading" message="Restarting the draft" />
  if (hold || !state.url) return <StateView state="loading" message="Setting up your app…" />
  return (
    <iframe
      key={state.reload}
      src={state.url}
      title="App preview"
      className="tw:min-h-0 tw:w-full tw:flex-1 tw:rounded-md tw:border tw:border-border"
    />
  )
}

function CodePane({
  preview,
  state,
  api,
  app,
  turnInFlight,
  onAsk,
  onSendToAgnes,
  handleRef,
  onDirtyChange,
}: {
  preview: AppPreview
  state: AppPreviewState
  api: ApiClient
  app: DataAppDetail
  turnInFlight: boolean
  onAsk: (context: AskContext) => void
  onSendToAgnes: (text: string) => void
  handleRef?: MutableRefObject<AppPaneHandle | null>
  onDirtyChange?: (dirty: boolean) => void
}) {
  const brand = useBrand()
  const detailApi = useMemo(() => dataAppDetailApi(api), [api])
  const [tab, setTab] = useState<'preview' | 'code' | 'changes'>('preview')
  const session = useCodeSession({
    api,
    app,
    slug: app.slug,
    locked: turnInFlight,
    active: tab !== 'preview',
  })
  const turn = useTurnChanges({ api, slug: session.slug, turnInFlight })
  const [restarting, setRestarting] = useState(false)
  const [restartNonce, setRestartNonce] = useState(0)
  const seenNonce = useRef(0)
  const [confirmClose, setConfirmClose] = useState(false)
  const onDraft = Boolean(app.is_draft) || session.slug !== app.slug
  const liveSlug = app.parent_slug ?? (app.is_draft ? null : app.slug)
  const live = useQuery({
    queryKey: DETAIL_QUERY_KEY(liveSlug ?? ''),
    queryFn: () => detailApi.get(liveSlug ?? ''),
    enabled: liveSlug !== null && liveSlug !== app.slug,
  })
  const deployedAt = (liveSlug === app.slug ? app : live.data)?.last_deploy_at ?? null
  const changed = session.changes.data?.files.length ?? 0

  const { setViewing } = session
  const viewingOther = session.viewing.kind !== 'mine'
  useEffect(() => {
    if (turnInFlight && viewingOther) setViewing({ kind: 'mine' })
  }, [turnInFlight, viewingOther, setViewing])

  const { setReviewRange } = session
  useEffect(() => {
    if (!turn.last) setReviewRange(null)
  }, [turn.last, setReviewRange])

  const turnEnd = turn.last?.end ?? null
  const seenTurnEnd = useRef<string | null>(null)
  useEffect(() => {
    if (turnEnd === null || turnEnd === seenTurnEnd.current) return
    seenTurnEnd.current = turnEnd
    setRestartNonce((n) => n + 1)
  }, [turnEnd])
  const paneTurn: TurnChanges = {
    ...turn,
    undo: async () => {
      const result = await turn.undo()
      if (result.restored.length > 0) setRestartNonce((n) => n + 1)
      return result
    },
  }

  const latest = useRef(session)
  useEffect(() => {
    latest.current = session
  })
  useEffect(() => {
    if (!handleRef) return
    handleRef.current = {
      hasUnsaved: () => latest.current.dirty,
      flush: () => (latest.current.dirty ? latest.current.save() : Promise.resolve(true)),
    }
    return () => {
      handleRef.current = null
    }
  }, [handleRef])

  useEffect(() => {
    if (!onDirtyChange) return
    onDirtyChange(session.dirty)
  }, [onDirtyChange, session.dirty])
  useEffect(() => {
    if (!onDirtyChange) return
    return () => onDirtyChange(false)
  }, [onDirtyChange])

  useEffect(() => {
    if (!session.dirty) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [session.dirty])

  const saved = session.saved
  const previewRef = useRef(preview)
  useEffect(() => {
    previewRef.current = preview
  })
  useEffect(() => {
    const forced = restartNonce !== seenNonce.current
    seenNonce.current = restartNonce
    if (!saved && !forced) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const target = latest.current.slug
    const switching = target !== previewRef.current.state?.slug
    const restart = forced || saved?.reload === 'restart' || switching
    if (!restart) {
      previewRef.current.refresh()
      return
    }
    setRestarting(true)
    const startedAt = Date.now()
    const finish = () => {
      if (cancelled) return
      setRestarting(false)
      previewRef.current.refresh()
    }
    const check = () => {
      detailApi.get(target).then(
        (detail) => {
          if (cancelled) return
          if (switching && previewRef.current.state?.slug !== target) {
            previewRef.current.open(target, `/apps/${encodeURIComponent(target)}/`)
          }
          if (detail.state === 'running' || Date.now() - startedAt > RESTART_GIVE_UP_MS) finish()
          else timer = setTimeout(check, RESTART_POLL_MS)
        },
        () => {
          if (cancelled) return
          if (Date.now() - startedAt > RESTART_GIVE_UP_MS) finish()
          else timer = setTimeout(check, RESTART_POLL_MS)
        },
      )
    }
    timer = setTimeout(check, RESTART_FIRST_CHECK_MS)
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [saved, restartNonce, detailApi])

  const tabs: SidePanelTabs = {
    label: 'App view',
    value: tab,
    onChange: (next) => {
      if (next === 'preview' || next === 'code' || next === 'changes') setTab(next)
    },
    items: [
      { value: 'preview', label: 'Preview' },
      { value: 'code', label: 'Code' },
      {
        value: 'changes',
        label: 'Changes',
        flag: changed > 0 ? pluralize(changed, 'changed file') : undefined,
      },
    ],
  }
  const bar: ReactNode = (
    <>
      {onDraft && changed > 0 ? <StatusMark tone="unpublished" /> : null}
      <PublishControl
        session={session}
        onPublished={(result) => {
          if (result.draft_removed) preview.close()
        }}
      />
      {liveSlug ? (
        <span className="tw:text-sm tw:text-muted-foreground">
          {deployedAt ? (
            <>
              Live, deployed <Timestamp value={deployedAt} mode="relative" />
            </>
          ) : (
            'Live'
          )}
        </span>
      ) : null}
    </>
  )

  return (
    <SidePanel
      docked
      open
      onOpenChange={(next) => {
        if (next) return
        if (session.dirty) setConfirmClose(true)
        else preview.close()
      }}
      title="App preview"
      closeLabel="Close preview"
      tabs={tabs}
      bar={{ buttons: bar }}
    >
      <div className="tw:flex tw:h-full tw:min-h-0 tw:flex-col">
        <div
          className={tab === 'preview' ? 'tw:flex tw:min-h-0 tw:flex-1 tw:flex-col' : 'tw:hidden'}
        >
          {onDraft ? (
            <CopyFromLiveNote api={api} app={app} onRestart={() => setRestartNonce((n) => n + 1)} />
          ) : null}
          {app.is_draft ? <DraftJobs api={api} app={app} liveApp={live.data} /> : null}
          <PreviewBody preview={preview} state={state} hold={false} restarting={restarting} />
        </div>
        {tab !== 'preview' ? (
          <div
            className={`tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:gap-3 tw:overflow-x-hidden${tab === 'changes' ? ' tw:overflow-y-auto' : ''}`}
          >
            {turnInFlight && app.can_edit ? (
              <Note tone="neutral">
                {brand.full} is working on the app. You can edit again when she finishes.
              </Note>
            ) : null}
            <TurnChangesNote
              turn={paneTurn}
              canUndo={Boolean(app.can_edit) && !turnInFlight}
              onReview={() => {
                if (!turn.last) return
                session.setReviewRange({ base: turn.last.start, head: turn.last.end })
                setTab('changes')
              }}
            />
            <CodeWorkspace
              session={session}
              view={tab}
              isDraft={onDraft}
              onOpenFile={() => setTab('code')}
              onAsk={onAsk}
              askAgnes={{ kind: 'send', onSend: onSendToAgnes }}
              actions={
                <FullScreenLink
                  slug={session.slug}
                  path={session.openPath}
                  view={viewParam(session.viewing)}
                  disabledReason={session.locked ? `Wait until ${brand.full} finishes` : undefined}
                />
              }
              fill
            />
          </div>
        ) : null}
      </div>
      <ConfirmAction
        open={confirmClose}
        title="Discard unsaved edits?"
        body="Edits you have not saved will be lost."
        confirmLabel="Discard"
        busy={false}
        onCancel={() => setConfirmClose(false)}
        onConfirm={() => {
          setConfirmClose(false)
          preview.close()
        }}
      />
    </SidePanel>
  )
}

export const AppPreviewPane = ({
  preview,
  api,
  turnInFlight,
  onAsk,
  onSendToAgnes,
  handleRef,
  onDirtyChange,
}: {
  preview: AppPreview
  api: ApiClient
  turnInFlight: boolean
  onAsk: (context: AskContext) => void
  onSendToAgnes: (text: string) => void
  handleRef?: MutableRefObject<AppPaneHandle | null>
  onDirtyChange?: (dirty: boolean) => void
}) => {
  const { state } = preview
  const detailApi = useMemo(() => dataAppDetailApi(api), [api])
  const slug = state?.slug ?? ''
  const detail = useQuery({
    queryKey: DETAIL_QUERY_KEY(slug),
    queryFn: () => detailApi.get(slug),
    enabled: slug !== '',
    retry: false,
  })
  if (!state) return null
  const app = detail.data
  if (app && app.repo_mode !== 'external') {
    return (
      <CodePane
        preview={preview}
        state={state}
        api={api}
        app={app}
        turnInFlight={turnInFlight}
        onAsk={onAsk}
        onSendToAgnes={onSendToAgnes}
        handleRef={handleRef}
        onDirtyChange={onDirtyChange}
      />
    )
  }
  return (
    <SidePanel
      docked
      open
      onOpenChange={(next) => {
        if (!next) preview.close()
      }}
      title="App preview"
      closeLabel="Close preview"
    >
      <div className="tw:flex tw:h-full tw:min-h-0 tw:flex-col">
        <PreviewBody preview={preview} state={state} hold={detail.isPending} restarting={false} />
      </div>
    </SidePanel>
  )
}
