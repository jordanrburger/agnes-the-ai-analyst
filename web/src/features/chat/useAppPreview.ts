import { useCallback, useEffect, useRef, useState } from 'react'
import type { DataAppDirective, ServerFrame } from '../../api/chatFrames'
import type { ChatApi } from './api'
import {
  directiveOf,
  isCredentialsTool,
  isPreviewTool,
  previewErrorMessage,
  sameOriginUrl,
  bareToolName,
} from './dataApp'
import { useLookNext } from '../../patterns'
import { unwrapped } from './toolText'
import type { SidePane } from './useSidePane'

export interface AppPreviewState {
  slug: string
  url: string | null
  href: string | null
  error: string | null
  reload: number
}

export interface AppPreview {
  state: AppPreviewState | null
  paneErrored: ReadonlySet<string>
  onFrame: (frame: ServerFrame) => void
  close: () => void
  open: (slug: string, url: string) => void
  refresh: () => void
}

const EMPTY: ReadonlySet<string> = new Set()

export const useAppPreview = (
  client: ChatApi,
  chatId: string | null,
  sidePane: SidePane,
): AppPreview => {
  const [state, setState] = useState<AppPreviewState | null>(null)
  const [paneErrored, setPaneErrored] = useState<ReadonlySet<string>>(EMPTY)
  const next = useLookNext()
  const latest = useRef(state)
  const calls = useRef(new Map<string, string>())
  const applied = useRef(new Set<string>())
  const token = useRef(0)
  const active = sidePane.isOpen('app')
  const closePane = sidePane.close

  useEffect(() => {
    latest.current = state
  })

  useEffect(() => {
    if (!active) setState(null)
  }, [active])

  useEffect(() => {
    token.current += 1
    calls.current.clear()
    applied.current.clear()
    setState(null)
    setPaneErrored(EMPTY)
    closePane('app')
  }, [chatId, closePane])

  const close = useCallback(() => {
    token.current += 1
    setState(null)
    sidePane.close('app')
  }, [sidePane])

  const show = useCallback(
    (directive: Extract<DataAppDirective, { render: 'data_app_preview' }>) => {
      token.current += 1
      const mine = token.current
      const target = directive.url ? sameOriginUrl(directive.url, window.location.origin) : null
      setState({ slug: directive.slug, url: null, href: target, error: null, reload: 0 })
      sidePane.open('app')
      if (!target) return
      client.previewGrant(directive.slug).then(
        () => {
          if (token.current !== mine) return
          setState((current) => (current ? { ...current, url: target } : current))
        },
        () => {
          if (token.current !== mine) return
          const error = previewErrorMessage(undefined)
          setState((current) => (current ? { ...current, error } : current))
        },
      )
    },
    [client, sidePane],
  )

  const apply = useCallback(
    (directive: DataAppDirective) => {
      switch (directive.render) {
        case 'data_app_preview':
          if (latest.current || !next) show(directive)
          return
        case 'data_app_preview_refresh':
          setState((current) =>
            current && current.slug === directive.slug && current.url
              ? { ...current, reload: current.reload + 1 }
              : current,
          )
          return
        case 'data_app_preview_close': {
          const current = latest.current
          if (!current) return
          if (current.slug && directive.slug && current.slug !== directive.slug) return
          close()
          return
        }
        default:
          return
      }
    },
    [show, close, next],
  )

  const onFrame = useCallback(
    (frame: ServerFrame) => {
      if (frame.type === 'tool_call') {
        if (isPreviewTool(frame.tool) && frame.tool_use_id) {
          calls.current.set(frame.tool_use_id, bareToolName(frame.tool))
        }
        return
      }
      if (frame.type !== 'tool_result') return
      const id = frame.tool_use_id ?? ''
      const tracked = id ? calls.current.get(id) : undefined
      if (tracked === undefined && !isPreviewTool(frame.tool)) return
      if (id) {
        if (applied.current.has(id)) return
        applied.current.add(id)
        calls.current.delete(id)
      }
      const directive = directiveOf(frame.result)
      if (directive) {
        apply(directive)
        return
      }
      const tool = tracked ?? bareToolName(frame.tool ?? '')
      if (isCredentialsTool(tool) || !latest.current) return
      const message = previewErrorMessage(
        frame.result === undefined || frame.result === null ? undefined : unwrapped(frame.result),
      )
      setState((current) => (current ? { ...current, error: message } : current))
      if (id) setPaneErrored((current) => new Set([...current, id]))
    },
    [apply],
  )

  const open = useCallback(
    (slug: string, url: string) => show({ render: 'data_app_preview', slug, url }),
    [show],
  )

  const refresh = useCallback(
    () =>
      setState((current) =>
        current && current.url ? { ...current, reload: current.reload + 1 } : current,
      ),
    [],
  )

  return { state, paneErrored, onFrame, close, open, refresh }
}
