import { useCallback, useEffect, useRef, useState } from 'react'
import { failureText } from './problems'
import type { SkillBuilder } from './useSkillBuilder'

export type PreviewSession =
  | { kind: 'idle' }
  | { kind: 'locked' }
  | { kind: 'opening' }
  | { kind: 'ready'; id: string; key: string; agent: string | null }
  | { kind: 'failed'; message: string }

const SETTLE_MS = 600

export const previewSrc = (id: string, agent: string | null) =>
  `/chat?${new URLSearchParams({ embedded: '1', session: id, ...(agent ? { agent } : {}) }).toString()}`

export function usePreviewSession(builder: SkillBuilder, active: boolean) {
  const { client, type, draft } = builder
  const [state, setState] = useState<PreviewSession>({ kind: 'idle' })
  const [restarts, setRestarts] = useState(0)
  const current = useRef<string | null>(null)
  const live = type === 'skill' || type === 'agent'
  const body = draft.body.trim()
  const key = `${type}|${restarts}|${draft.name}|${draft.body}`

  const archive = useCallback(() => {
    const id = current.current
    current.current = null
    if (id) void client.archivePreview(id).catch(() => undefined)
  }, [client])
  const readyKey = state.kind === 'ready' ? state.key : null
  const name = draft.name
  const text = draft.body

  useEffect(() => {
    if (active) return
    archive()
    setState({ kind: 'idle' })
  }, [active, archive])

  useEffect(() => {
    if (!active || !live) return
    if (!body) {
      archive()
      setState({ kind: 'locked' })
      return
    }
    if (readyKey === key) return
    let cancelled = false
    const timer = window.setTimeout(() => {
      archive()
      setState({ kind: 'opening' })
      const open =
        type === 'agent'
          ? client.previewAgent(name, body).then(async (slug) => ({
              id: await client.openPreview({ agentSlug: slug }),
              agent: slug,
            }))
          : client.openPreview({ skill: { name, body: text } }).then((id) => ({ id, agent: null }))
      open.then(
        ({ id, agent }) => {
          if (cancelled) {
            void client.archivePreview(id).catch(() => undefined)
            return
          }
          current.current = id
          setState({ kind: 'ready', id, key, agent })
        },
        (error: unknown) => {
          if (!cancelled)
            setState({
              kind: 'failed',
              message: `Could not start a preview (${failureText(error)}).`,
            })
        },
      )
    }, SETTLE_MS)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [active, live, body, key, readyKey, type, client, name, text, archive])

  useEffect(() => {
    const leave = () => {
      archive()
      setState({ kind: 'idle' })
    }
    window.addEventListener('pagehide', leave)
    return () => {
      window.removeEventListener('pagehide', leave)
      archive()
    }
  }, [archive])

  useEffect(() => {
    archive()
    setState({ kind: 'idle' })
  }, [type, archive])

  return {
    state,
    live,
    restart: () => {
      archive()
      setState({ kind: 'idle' })
      setRestarts((n) => n + 1)
    },
  }
}
