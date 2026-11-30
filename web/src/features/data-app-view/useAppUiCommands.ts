import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { uiCommandsApi } from './api'
import {
  DECLINED_REPORT,
  FRAME_COMMAND_TIMEOUT_MS,
  FRAME_SILENT_REPORT,
  commandMessage,
  commandResultFromFrame,
  uiCommandsFrom,
  type UiCommand,
  type UiCommandReport,
} from './model'

const POLL_WAIT_S = 25
const RETRY_MS = 5000

export interface AppUiCommands {
  confirming: UiCommand | null
  allow: () => void
  decline: () => void
}

interface Options {
  api: ApiClient
  slug: string
  enabled: boolean
  origin: string
  frameWindow: () => Window | null
  onForwarded?: () => void
}

export function useAppUiCommands({
  api,
  slug,
  enabled,
  origin,
  frameWindow,
  onForwarded,
}: Options): AppUiCommands {
  const client = useMemo(() => uiCommandsApi(api), [api])
  const [confirming, setConfirming] = useState<UiCommand | null>(null)
  const decision = useRef<((allowed: boolean) => void) | null>(null)
  const frame = useRef(frameWindow)
  const forwarded = useRef(onForwarded)
  useEffect(() => {
    frame.current = frameWindow
    forwarded.current = onForwarded
  })

  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    const queue: UiCommand[] = []
    let draining = false
    let waiting: { id: string; settle: (report: UiCommandReport) => void } | null = null

    const onMessage = (event: MessageEvent) => {
      if (waiting === null || event.origin !== origin) return
      if (event.source === null || event.source !== frame.current()) return
      const report = commandResultFromFrame(event.data, waiting.id)
      if (report !== null) waiting.settle(report)
    }
    window.addEventListener('message', onMessage)

    const forward = (command: UiCommand) =>
      new Promise<UiCommandReport>((resolve) => {
        const target = frame.current()
        if (target === null) {
          resolve({ ok: false, message: 'The app is not showing.' })
          return
        }
        const timer = setTimeout(() => settle(FRAME_SILENT_REPORT), FRAME_COMMAND_TIMEOUT_MS)
        const settle = (report: UiCommandReport) => {
          clearTimeout(timer)
          waiting = null
          resolve(report)
        }
        waiting = { id: command.id, settle }
        target.postMessage(commandMessage(command), origin)
        forwarded.current?.()
      })

    const deadlines = new Map<string, number>()
    const expired = (command: UiCommand) => Date.now() >= (deadlines.get(command.id) ?? 0)

    const confirm = (command: UiCommand) =>
      new Promise<boolean | null>((resolve) => {
        const finish = (outcome: boolean | null) => {
          clearTimeout(timer)
          decision.current = null
          setConfirming(null)
          resolve(outcome)
        }
        const timer = setTimeout(
          () => finish(null),
          Math.max(0, (deadlines.get(command.id) ?? 0) - Date.now()),
        )
        decision.current = (allowed) => finish(expired(command) ? null : allowed)
        setConfirming(command)
      })

    const handle = async (command: UiCommand) => {
      if (expired(command)) {
        deadlines.delete(command.id)
        return
      }
      let report: UiCommandReport
      if (command.destructive) {
        const allowed = await confirm(command)
        if (allowed === null) {
          deadlines.delete(command.id)
          return
        }
        report = allowed ? await forward(command) : DECLINED_REPORT
      } else {
        report = await forward(command)
      }
      deadlines.delete(command.id)
      try {
        await client.report(slug, command.id, report)
      } catch {
        return
      }
    }

    const drain = async () => {
      if (draining) return
      draining = true
      while (queue.length > 0 && !controller.signal.aborted) {
        const next = queue.shift()
        if (next) await handle(next)
      }
      draining = false
    }

    const sleep = (ms: number) =>
      new Promise<void>((resolve) => {
        const timer = setTimeout(resolve, ms)
        controller.signal.addEventListener('abort', () => {
          clearTimeout(timer)
          resolve()
        })
      })

    const poll = async () => {
      while (!controller.signal.aborted) {
        try {
          const data = await client.poll(slug, POLL_WAIT_S, controller.signal)
          const received = uiCommandsFrom(data)
          for (const command of received)
            deadlines.set(command.id, Date.now() + command.expiresInMs)
          queue.push(...received)
          void drain()
        } catch (error) {
          if (controller.signal.aborted) return
          if (error instanceof ApiError && (error.status === 403 || error.status === 404)) return
          await sleep(RETRY_MS)
        }
      }
    }
    void poll()

    return () => {
      controller.abort()
      window.removeEventListener('message', onMessage)
      waiting?.settle(FRAME_SILENT_REPORT)
      decision.current?.(false)
    }
  }, [client, slug, enabled, origin])

  const allow = useCallback(() => decision.current?.(true), [])
  const decline = useCallback(() => decision.current?.(false), [])
  return { confirming, allow, decline }
}
