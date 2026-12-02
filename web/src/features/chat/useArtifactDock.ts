import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  frameUrl,
  gateCopy,
  isReaderHost,
  mintErrorCopy,
  NO_READER_HOST,
  OPEN_FAILED,
  OPENING,
  unreachableCopy,
  type DockTarget,
} from './artifactTarget'
import {
  acceptFrame,
  DEFAULT_DOCK_MODE,
  MODE_SETTLE_MS,
  selectionTarget,
  withTarget,
  type DockMode,
  type PendingCapture,
} from './artifactSelection'
import { artifactsApi } from './artifactsApi'
import type { SelectionWire } from './contextSelection'

const RESULT_ID = /^[A-Za-z0-9_-]{1,64}$/

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const readerActing = (frame: HTMLIFrameElement | null): boolean => {
  if (!frame || document.activeElement !== frame) return false
  const activation = navigator.userActivation
  if (!activation || typeof activation.isActive !== 'boolean') return true
  return activation.isActive
}

export interface ArtifactDockOptions {
  api: ApiClient
  brand: string
  readerOrigin: string
  selection: SelectionWire | null
  setSelection: (selection: SelectionWire | null) => void
}

export const useArtifactDock = ({
  api,
  brand,
  readerOrigin,
  selection,
  setSelection,
}: ArtifactDockOptions) => {
  const artifacts = useMemo(() => artifactsApi(api), [api])
  const [target, setTarget] = useState<DockTarget | null>(null)
  const [status, setStatus] = useState('')
  const [src, setSrc] = useState<string | null>(null)
  const [mode, setModeState] = useState<DockMode>(DEFAULT_DOCK_MODE)
  const [frameKey, setFrameKey] = useState(0)
  const frameRef = useRef<HTMLIFrameElement | null>(null)
  const generation = useRef(0)
  const loaded = useRef(false)
  const pending = useRef<readonly PendingCapture[]>([])
  const modeChangedAt = useRef(Number.NEGATIVE_INFINITY)
  const live = useRef({ mode, selection, target })
  const frameShown = useRef(true)

  useEffect(() => {
    live.current = { mode, selection, target }
  })

  const reset = useCallback(() => {
    loaded.current = false
    pending.current = []
    setSrc(null)
    setFrameKey((key) => key + 1)
    setModeState(DEFAULT_DOCK_MODE)
    setSelection(null)
  }, [setSelection])

  const show = useCallback(
    async (next: DockTarget | null): Promise<boolean> => {
      generation.current += 1
      const mine = generation.current
      reset()
      setTarget(next)
      if (!next) {
        setStatus('')
        return false
      }
      if (!isReaderHost(next.url, readerOrigin)) {
        setStatus(NO_READER_HOST)
        return false
      }
      setStatus(OPENING)
      const minted = await artifacts.embedCode(next.ref, next.version, 'ask').catch(() => null)
      if (mine !== generation.current) return false
      if (minted === null) {
        setStatus(unreachableCopy(brand))
        return false
      }
      if (!minted.ok) {
        setStatus(mintErrorCopy(minted.status, minted.code))
        return false
      }
      if (!minted.code) {
        setStatus(OPEN_FAILED)
        return false
      }
      setStatus('')
      setSrc(frameUrl(next, minted.code))
      loaded.current = true
      return true
    },
    [artifacts, brand, readerOrigin, reset],
  )

  const hide = useCallback(() => {
    generation.current += 1
    reset()
    setTarget(null)
    setStatus('')
  }, [reset])

  const postMode = useCallback((next: DockMode) => {
    if (!loaded.current) return
    frameRef.current?.contentWindow?.postMessage({ type: 'ask-mode', mode: next }, '*')
  }, [])

  const setMode = useCallback(
    (next: DockMode) => {
      setModeState(next)
      pending.current = []
      modeChangedAt.current = Date.now()
      postMode(next)
    },
    [postMode],
  )

  useEffect(() => {
    if (!target) return
    const onMessage = (event: MessageEvent) => {
      const frame = frameRef.current
      const current = live.current.target
      if (!frame || !current || event.source !== frame.contentWindow) return
      if (event.origin !== 'null' && event.origin !== readerOrigin) return
      const data: unknown = event.data
      if (!isRecord(data) || typeof data.type !== 'string') return
      if (data.type === 'agnes-artifact-embed-gate') {
        loaded.current = false
        setStatus(gateCopy(data.reason))
        return
      }
      if (data.type === 'ask-ready') {
        postMode(live.current.mode)
        return
      }
      if (!frameShown.current) return
      if (data.type === 'open-numbers') {
        const result =
          typeof data.result === 'string' && RESULT_ID.test(data.result) ? data.result : ''
        const url = `${current.url}/numbers${result ? `?result=${encodeURIComponent(result)}` : ''}`
        if (isReaderHost(current.url, readerOrigin)) window.open(url, '_blank', 'noopener')
        return
      }
      if (Date.now() - modeChangedAt.current < MODE_SETTLE_MS) return
      const outcome = acceptFrame(pending.current, data, {
        mode: live.current.mode,
        staged: live.current.selection !== null,
        acting: readerActing(frame),
        now: Date.now(),
      })
      pending.current = outcome.pending
      if (outcome.selection) setSelection(withTarget(outcome.selection, current))
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [target, readerOrigin, postMode, setSelection])

  const canRestore = useCallback((wire: SelectionWire | null): boolean => {
    const current = live.current.target
    const wanted = wire ? selectionTarget(wire) : null
    return (
      loaded.current &&
      current !== null &&
      wanted !== null &&
      wanted.artifact === current.ref &&
      wanted.version === current.version &&
      live.current.selection === null
    )
  }, [])

  const setFrameShown = useCallback((shown: boolean) => {
    frameShown.current = shown
    if (!shown) pending.current = []
  }, [])

  return {
    target,
    status,
    src,
    mode,
    frameKey,
    frameRef,
    readerOrigin,
    show,
    hide,
    setMode,
    setFrameShown,
    canRestore,
  }
}

export type ArtifactDock = ReturnType<typeof useArtifactDock>
