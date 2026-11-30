import { useEffect, useRef, useState } from 'react'
import type { ArtifactDetailApi } from './api'
import { embedSrc } from './model'

export interface EmbedFrames {
  fromRef: React.RefObject<HTMLIFrameElement | null>
  toRef: React.RefObject<HTMLIFrameElement | null>
  sources: { from: string; to: string } | null
  gate: unknown
}

const messageType = (data: unknown): string | null =>
  typeof data === 'object' && data !== null && 'type' in data && typeof data.type === 'string'
    ? data.type
    : null

const field = (data: unknown, key: string): unknown =>
  typeof data === 'object' && data !== null && key in data
    ? Object.entries(data).find(([name]) => name === key)?.[1]
    : undefined

export function useEmbedFrames(
  client: ArtifactDetailApi,
  artifactId: string,
  readerUrl: string | null | undefined,
  pair: [number, number],
  active: boolean,
  scrollTogether: boolean,
): EmbedFrames {
  const fromRef = useRef<HTMLIFrameElement | null>(null)
  const toRef = useRef<HTMLIFrameElement | null>(null)
  const [sources, setSources] = useState<{ from: string; to: string } | null>(null)
  const [gate, setGate] = useState<unknown>(null)
  const [from, to] = pair

  useEffect(() => {
    if (!active || !readerUrl) return
    let current = true
    setGate(null)
    client
      .embedCodes(artifactId, [from, to])
      .then((result) => result.codes)
      .catch(() => ({}) satisfies Record<string, string>)
      .then((codes: Record<string, string>) => {
        if (!current) return
        const scheme = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'
        setSources({
          from: embedSrc(readerUrl, from, to, codes[String(from)], scheme),
          to: embedSrc(readerUrl, to, from, codes[String(to)], scheme),
        })
      })
    return () => {
      current = false
    }
  }, [client, artifactId, readerUrl, from, to, active])

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const frames = [fromRef.current, toRef.current]
      const index = frames.findIndex((frame) => frame && event.source === frame.contentWindow)
      if (index < 0) return
      const type = messageType(event.data)
      if (type === 'agnes-artifact-embed-gate') setGate(field(event.data, 'reason') ?? 'session')
      if (type === 'agnes-embed-scroll' && scrollTogether) {
        const other = frames[index === 0 ? 1 : 0]
        other?.contentWindow?.postMessage(
          { type: 'agnes-embed-scroll-to', ratio: Number(field(event.data, 'ratio')) || 0 },
          '*',
        )
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [scrollTogether])

  return { fromRef, toRef, sources, gate }
}
