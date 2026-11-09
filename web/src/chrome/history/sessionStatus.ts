import { useSyncExternalStore } from 'react'
import type { ApiClient } from '../../api/client'
import type { BackgroundResultReadyFrame } from '../../api/chatFrames'
import {
  attentionCount,
  compareAt,
  deriveIndicator,
  notificationCopy,
  shouldNotify,
  type Indicator,
  type SessionRow,
  type SessionStatus,
} from './model'

const SEEN_KEY = 'agnes.sessionStatus.seen'
const NOTIFY_PREF_KEY = 'agnes.notify.browser'
const PING_MS = 30000
const BACKOFF_MIN_MS = 1000
const BACKOFF_MAX_MS = 30000
const MAX_HARD_REJECTS = 3
const PAINT_GATE_MS = 2500

export const INDICATOR_LABEL: Record<Indicator, string> = {
  running: 'Running',
  attention: 'Needs your input',
  done: 'Finished',
  error: 'Failed',
}

const statusByChat = new Map<string, SessionStatus>()
const titles = new Map<string, string>()
const lastNotified = new Map<string, string>()
const listeners = new Set<() => void>()
let seen: Record<string, string> = loadSeen()
let currentChatId: string | null = null
let version = 0
let brand = 'Agnes'

function loadSeen(): Record<string, string> {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(SEEN_KEY) ?? 'null')
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, string>) : {}
  } catch {
    return {}
  }
}

function persistSeen() {
  try {
    localStorage.setItem(SEEN_KEY, JSON.stringify(seen))
  } catch {
    return
  }
}

function changed() {
  version += 1
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => void listeners.delete(listener)
}

export function useStatusVersion(): number {
  return useSyncExternalStore(subscribe, () => version)
}

export function indicatorFor(chatId: string): Indicator | null {
  return deriveIndicator(statusByChat.get(chatId), seen[chatId])
}

export function attention(): number {
  return attentionCount(statusByChat.values())
}

function record(chatId: string, status: SessionStatus | null | undefined): boolean {
  if (!status?.state) return false
  const known = statusByChat.get(chatId)
  if (known && compareAt(known.at ?? '', status.at ?? '') > 0) return false
  statusByChat.set(chatId, status.chat_id ? status : { ...status, chat_id: chatId })
  return true
}

export function absorbSessions(sessions: SessionRow[]) {
  let moved = false
  for (const s of sessions) {
    titles.set(s.id, s.title || 'Untitled chat')
    if (s.status && record(s.id, s.status)) moved = true
  }
  if (moved) changed()
}

function rememberSeen(chatId: string): boolean {
  const at = statusByChat.get(chatId)?.at ?? new Date().toISOString()
  if (seen[chatId] === at) return false
  seen = { ...seen, [chatId]: at }
  persistSeen()
  return true
}

export function markSeen(chatId: string | null) {
  if (!chatId) return
  if (rememberSeen(chatId)) changed()
}

export function setCurrent(chatId: string | null) {
  currentChatId = chatId
}

export function getStatus(chatId: string): SessionStatus | null {
  return statusByChat.get(chatId) ?? null
}

export function setBrand(name: string) {
  brand = name
}

function notificationsSupported() {
  return 'Notification' in window
}

export function isBrowserNotifyEnabled(): boolean {
  if (!notificationsSupported()) return false
  let pref: string | null
  try {
    pref = localStorage.getItem(NOTIFY_PREF_KEY)
  } catch {
    pref = null
  }
  return pref === '1' && window.Notification.permission === 'granted'
}

export function enableBrowserNotifications(): Promise<string> {
  if (!notificationsSupported()) return Promise.resolve('unsupported')
  const Notif = window.Notification
  const settle = (permission: string) => {
    if (permission === 'granted') {
      try {
        localStorage.setItem(NOTIFY_PREF_KEY, '1')
      } catch {
        return permission
      }
    }
    return permission
  }
  if (Notif.permission !== 'default') return Promise.resolve(settle(Notif.permission))
  return Notif.requestPermission().then(
    (permission) => settle(permission),
    () => settle(Notif.permission),
  )
}

export function disableBrowserNotifications() {
  try {
    localStorage.removeItem(NOTIFY_PREF_KEY)
  } catch {
    return
  }
}

let openSession: (chatId: string) => void = (chatId) => {
  window.location.href = `/chat?session=${encodeURIComponent(chatId)}`
}

export function setSessionOpener(open: (chatId: string) => void) {
  openSession = open
}

function notify(chatId: string, status: SessionStatus) {
  if (!notificationsSupported()) return
  const key = `${status.state}|${status.at ?? ''}`
  if (lastNotified.get(chatId) === key) return
  lastNotified.set(chatId, key)
  const copy = notificationCopy(status, titles.get(chatId) ?? '', brand)
  let note: Notification
  try {
    note = new window.Notification(copy.title, {
      body: copy.body,
      tag: `agnes-session-${chatId}`,
      icon: document.querySelector<HTMLLinkElement>('link[rel="icon"]')?.href || undefined,
    })
  } catch {
    return
  }
  note.onclick = () => {
    try {
      window.focus()
      openSession(chatId)
    } catch {
      return
    } finally {
      note.close()
    }
  }
}

export function apply(chatId: string, status: SessionStatus) {
  if (!chatId) return
  const prev = statusByChat.get(chatId) ?? null
  if (!record(chatId, status)) return
  const stored = statusByChat.get(chatId) ?? null
  const visible = document.visibilityState === 'visible'
  if (
    shouldNotify({
      status: stored,
      prev,
      currentChatId,
      visible,
      focused: document.hasFocus(),
      enabled: isBrowserNotifyEnabled(),
    }) &&
    stored
  )
    notify(chatId, stored)
  if (chatId === currentChatId && visible) rememberSeen(chatId)
  changed()
  document.dispatchEvent(
    new CustomEvent('agnes:session-status', {
      detail: { chatId, status: stored, indicator: indicatorFor(chatId) },
    }),
  )
}

function catchUpOnCurrent() {
  if (document.visibilityState !== 'visible' || !currentChatId) return
  const indicator = indicatorFor(currentChatId)
  if (indicator === 'done' || indicator === 'error') markSeen(currentChatId)
}

let painted = !openedByLink()
const waiting: (() => void)[] = []

function openedByLink(): boolean {
  if (typeof window === 'undefined' || window.parent !== window) return false
  if (window.location.pathname.replace(/\/$/, '') !== '/agents') return false
  const params = new URLSearchParams(window.location.search)
  return (
    params.has('open') &&
    !['section', 'schedule', 'drawer', 'tpl', 'template', 'new'].some((k) => params.has(k))
  )
}

export function releasePaint() {
  if (painted) return
  painted = true
  for (const run of waiting.splice(0)) run()
  changed()
}

export function isPainted() {
  return painted
}

function afterPaint(run: () => void) {
  if (painted) run()
  else waiting.push(run)
}

export const PAINT_DESTINATION = (pathname: string, searchStr: string) => {
  const params = new URLSearchParams(searchStr)
  const rest = [...params.keys()].filter((k) => k !== 'open' && k !== 'session' && k !== 'ask')
  return `${pathname}|${params.get('open')}|${rest.join(',')}`
}

let started = false

export function startSessionStatus(api: ApiClient, hydrate: () => Promise<SessionRow[]>) {
  if (started) return
  started = true
  publish()
  document.addEventListener('visibilitychange', catchUpOnCurrent)
  window.addEventListener('focus', catchUpOnCurrent)
  if (!painted) {
    window.addEventListener('message', (e: MessageEvent) => {
      const data: unknown = e.data
      if (
        e.origin === window.location.origin &&
        typeof data === 'object' &&
        data !== null &&
        'type' in data &&
        data.type === 'agnes:history-painted'
      )
        releasePaint()
    })
    window.setTimeout(releasePaint, PAINT_GATE_MS)
  }

  let sock: WebSocket | null = null
  let backoff = BACKOFF_MIN_MS
  let pingTimer: number | null = null
  let retryTimer: number | null = null
  let hardRejects = 0
  let stopped = false

  const stopPing = () => {
    if (pingTimer !== null) window.clearInterval(pingTimer)
    pingTimer = null
  }
  const stop = (reason: string) => {
    if (stopped) return
    stopped = true
    stopPing()
    if (retryTimer !== null) window.clearTimeout(retryTimer)
    retryTimer = null
    console.debug(`session status: ${reason}`)
  }
  const scheduleReconnect = () => {
    if (stopped || retryTimer !== null) return
    const delay = backoff
    backoff = Math.min(backoff * 2, BACKOFF_MAX_MS)
    retryTimer = window.setTimeout(() => {
      retryTimer = null
      void connect()
    }, delay)
  }
  const sync = async () => {
    let sessions: SessionRow[]
    try {
      sessions = await hydrate()
    } catch {
      return
    }
    for (const s of sessions) if (s.status) apply(s.id, s.status)
  }
  const connect = async () => {
    if (stopped || sock) return
    let wsUrl: string | undefined
    try {
      const { data, response } = await api.POST('/api/chat/status/ticket')
      if (!response.ok) {
        if ([401, 403, 404, 405, 501].includes(response.status)) {
          stop(`ticket refused (${response.status})`)
          return
        }
        scheduleReconnect()
        return
      }
      wsUrl = (data as { ws_url?: string } | undefined)?.ws_url
    } catch {
      scheduleReconnect()
      return
    }
    if (!wsUrl) {
      stop('ticket carried no ws_url')
      return
    }
    const proto = window.location.protocol === 'https:' ? 'wss://' : 'ws://'
    let next: WebSocket
    try {
      next = new WebSocket(proto + window.location.host + wsUrl)
    } catch {
      scheduleReconnect()
      return
    }
    sock = next
    next.onmessage = (ev: MessageEvent) => {
      let frame: unknown
      try {
        frame = JSON.parse(String(ev.data))
      } catch {
        return
      }
      if (!frame || typeof frame !== 'object' || !('type' in frame)) return
      if (frame.type === 'ready') {
        backoff = BACKOFF_MIN_MS
        hardRejects = 0
        stopPing()
        pingTimer = window.setInterval(() => {
          if (sock?.readyState !== 1) return
          try {
            sock.send(JSON.stringify({ type: 'ping' }))
          } catch {
            return
          }
        }, PING_MS)
        void sync()
        return
      }
      if (frame.type === 'voice_call') {
        window.dispatchEvent(new CustomEvent('agnes:voice-call', { detail: frame }))
        return
      }
      if (
        frame.type === 'background_result_ready' &&
        'chat_id' in frame &&
        typeof frame.chat_id === 'string' &&
        'message_id' in frame &&
        typeof frame.message_id === 'string' &&
        'run_id' in frame &&
        typeof frame.run_id === 'string'
      ) {
        window.dispatchEvent(
          new CustomEvent<BackgroundResultReadyFrame>('agnes:background-result-ready', {
            detail: {
              type: 'background_result_ready',
              chat_id: frame.chat_id,
              message_id: frame.message_id,
              run_id: frame.run_id,
            },
          }),
        )
        return
      }
      if (
        frame.type === 'session_status' &&
        'chat_id' in frame &&
        typeof frame.chat_id === 'string'
      )
        apply(frame.chat_id, frame as unknown as SessionStatus)
    }
    next.onclose = (ev: CloseEvent) => {
      sock = null
      stopPing()
      if (stopped) return
      if (ev.code === 4403 || ev.code === 4503) {
        hardRejects += 1
        if (hardRejects >= MAX_HARD_REJECTS) {
          stop(`status stream refused ${hardRejects}x (${ev.code})`)
          return
        }
      }
      scheduleReconnect()
    }
  }
  afterPaint(() => void connect())
}

function publish() {
  const host = window as unknown as Record<string, unknown>
  if (host.agnesSessionStatus) return
  host.agnesSessionStatus = {
    decorateRow: () => undefined,
    apply,
    markSeen,
    setCurrent,
    getStatus,
    isBrowserNotifyEnabled,
    enableBrowserNotifications,
    disableBrowserNotifications,
    deriveIndicator,
    shouldNotify,
    notificationCopy,
    attentionCount: (map: Map<string, SessionStatus> | Record<string, SessionStatus>) =>
      attentionCount(map instanceof Map ? map.values() : Object.values(map)),
  }
}
