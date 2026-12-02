import { ApiError } from '../../api/errors'
import type { components } from '../../api/schema'
import { pluralize } from '../../patterns/pluralize'
import { Budget } from './bridge'

export type DataStatus = components['schemas']['ArtifactDataStatus']
export type DataProgress = components['schemas']['ArtifactDataProgress']

export type StatusFailure = 'none' | 'unavailable' | 'signed_out' | 'forbidden' | 'gone'

export type RefreshPhase =
  | 'idle'
  | 'checking'
  | 'cadence'
  | 'waiting'
  | 'running'
  | 'confirming'
  | 'done'
  | 'failed'
  | 'not_started'
  | 'unconfirmed'

export interface LiveDataState {
  status: DataStatus | null
  failure: StatusFailure
  progress: DataProgress | null
  refresh: RefreshPhase
  cadenceUntil: string | null
}

export interface LiveDataDeps {
  readStatus: (signal: AbortSignal) => Promise<DataStatus>
  readProgress: (signal: AbortSignal) => Promise<DataProgress>
  post: (message: { type: 'pub-data-refresh' | 'pub-data-sync' }) => void
  visible?: () => boolean
  now?: () => number
}

export const LIVE = {
  statusEveryMs: 60_000,
  firstReadMs: 5_000,
  hintDebounceMs: 2_000,
  hintReadsPerMinute: 20,
  readsPerMinute: 90,
  progressEveryMs: 1_000,
  progressHintMs: 300_000,
  progressCooldownMs: 30_000,
  refreshEveryMs: 2_000,
  refreshStartMs: 10_000,
  refreshDeadlineMs: 180_000,
  backoffMs: 5_000,
  backoffMaxMs: 60_000,
} as const

const EMPTY: LiveDataState = {
  status: null,
  failure: 'none',
  progress: null,
  refresh: 'idle',
  cadenceUntil: null,
}

const WAITING: ReadonlySet<RefreshPhase> = new Set(['checking', 'waiting', 'running', 'confirming'])

export class LiveData {
  state: LiveDataState = EMPTY
  private listeners = new Set<() => void>()
  private readonly now: () => number
  private readonly visible: () => boolean
  private readonly budget: Budget
  private readonly hintBudget: Budget
  private controllers = new Set<AbortController>()
  private timers = new Set<ReturnType<typeof setTimeout>>()
  private disposed = false
  private statusFlight: Promise<DataStatus | null> | null = null
  private again = false
  private retryTimer: ReturnType<typeof setTimeout> | null = null
  private hintTimer: ReturnType<typeof setTimeout> | null = null
  private everyTimer: ReturnType<typeof setInterval> | null = null
  private pausedUntil = 0
  private backoff: number = LIVE.backoffMs
  private progressDeadline = 0
  private progressLoop = false
  private progressFlight = false
  private progressIdle = 0
  private cooldownUntil = 0
  private refreshStarted = 0
  private baseline: { attempt: string | null } | null = null
  private refreshTimer: ReturnType<typeof setTimeout> | null = null
  private firstRead: ReturnType<typeof setTimeout> | null = null

  constructor(private readonly deps: LiveDataDeps) {
    this.now = deps.now ?? Date.now
    this.visible = deps.visible ?? (() => document.visibilityState !== 'hidden')
    this.budget = new Budget(LIVE.readsPerMinute, 60_000, this.now)
    this.hintBudget = new Budget(LIVE.hintReadsPerMinute, 60_000, this.now)
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  snapshot = () => this.state

  private set(next: Partial<LiveDataState>) {
    if (this.disposed) return
    this.state = { ...this.state, ...next }
    for (const listener of this.listeners) listener()
  }

  private later(work: () => void, ms: number) {
    const timer = setTimeout(() => {
      this.timers.delete(timer)
      if (!this.disposed) work()
    }, ms)
    this.timers.add(timer)
    return timer
  }

  private clear(timer: ReturnType<typeof setTimeout> | null) {
    if (timer === null) return
    clearTimeout(timer)
    this.timers.delete(timer)
  }

  start() {
    this.firstRead = this.later(() => this.opened(), LIVE.firstReadMs)
    this.everyTimer = setInterval(() => {
      if (!this.disposed && this.visible()) void this.read()
    }, LIVE.statusEveryMs)
  }

  dispose() {
    this.disposed = true
    for (const c of this.controllers) c.abort()
    this.controllers.clear()
    for (const t of this.timers) clearTimeout(t)
    this.timers.clear()
    if (this.everyTimer) clearInterval(this.everyTimer)
    this.listeners.clear()
    this.state = EMPTY
  }

  private opened() {
    this.clear(this.firstRead)
    this.firstRead = null
    void this.read()
  }

  frameLoaded() {
    if (this.firstRead !== null || this.statusFlight) return
    void this.read()
  }

  focus() {
    if (this.firstRead === null && this.visible()) void this.read()
  }

  hint(type: string) {
    if (this.disposed || this.state.failure === 'gone') return
    if (this.firstRead !== null && (type === 'pub-data' || type === 'pub-data-disconnected')) {
      this.opened()
      return
    }
    if (type === 'pub-data-progress') {
      if (this.state.status?.has_fetches) this.startProgress(LIVE.progressHintMs, true)
      return
    }
    if (type !== 'pub-data' && type !== 'pub-data-disconnected') return
    if (this.hintTimer !== null) return
    this.hintTimer = this.later(() => {
      this.hintTimer = null
      if (this.hintBudget.take()) void this.read()
    }, LIVE.hintDebounceMs)
  }

  read(): Promise<DataStatus | null> {
    if (this.disposed || this.state.failure === 'gone') return Promise.resolve(null)
    if (this.statusFlight) {
      this.again = true
      return this.statusFlight
    }
    const wait = Math.max(this.pausedUntil, this.budget.nextAt()) - this.now()
    if (wait > 0) {
      if (this.retryTimer === null)
        this.retryTimer = this.later(() => {
          this.retryTimer = null
          void this.read()
        }, wait)
      return Promise.resolve(null)
    }
    this.budget.take()
    const controller = new AbortController()
    this.controllers.add(controller)
    const flight = this.deps
      .readStatus(controller.signal)
      .then((status) => {
        this.backoff = LIVE.backoffMs
        this.apply(status)
        return status
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return null
        this.fail(error)
        return null
      })
      .finally(() => {
        this.controllers.delete(controller)
        this.statusFlight = null
        if (this.again && !this.disposed) {
          this.again = false
          void this.read()
        }
      })
    this.statusFlight = flight
    return flight
  }

  private fail(error: unknown) {
    const code = error instanceof ApiError ? error.status : 0
    if (code === 429) {
      this.pausedUntil = this.now() + this.backoff
      this.backoff = Math.min(this.backoff * 2, LIVE.backoffMaxMs)
      return
    }
    const failure: StatusFailure =
      code === 401
        ? 'signed_out'
        : code === 403
          ? 'forbidden'
          : code === 404
            ? 'gone'
            : 'unavailable'
    this.set({
      status: null,
      progress: null,
      failure,
      refresh: WAITING.has(this.state.refresh) ? 'unconfirmed' : this.state.refresh,
    })
    if (failure !== 'unavailable') this.stopRefresh()
  }

  private apply(status: DataStatus) {
    const before = this.state.status
    const reader = before && before.reader !== status.reader
    const own = WAITING.has(this.state.refresh)
    if (
      !own &&
      !reader &&
      before?.refreshed_at &&
      status.refreshed_at &&
      Date.parse(status.refreshed_at) > Date.parse(before.refreshed_at)
    )
      this.deps.post({ type: 'pub-data-sync' })
    this.set({
      status,
      failure: 'none',
      ...(reader ? { refresh: 'idle' as RefreshPhase, progress: null } : {}),
    })
    if (own && this.state.refresh !== 'checking') this.judge(status)
  }

  private judge(status: DataStatus) {
    const base = this.baseline
    if (!base) return
    const attempt = status.last_attempt?.at ?? null
    const job = status.refresh?.state ?? 'idle'
    const elapsed = this.now() - this.refreshStarted
    if (attempt !== base.attempt && (job === 'idle' || job === 'unobservable')) {
      this.finish(status.last_attempt?.outcome === 'failed' ? 'failed' : 'done')
      return
    }
    if (job === 'queued' || job === 'running') this.set({ refresh: 'running' })
    else if (job === 'unobservable') this.set({ refresh: 'confirming' })
    else if (elapsed >= LIVE.refreshStartMs && this.state.progress?.state !== 'running') {
      if (!status.can_refresh) this.finish('cadence', status.next_allowed_at ?? null)
      else this.finish('not_started')
      return
    }
    if (elapsed >= LIVE.refreshDeadlineMs) this.finish('unconfirmed')
  }

  private finish(phase: RefreshPhase, cadenceUntil: string | null = null) {
    this.stopRefresh()
    this.set({ refresh: phase, cadenceUntil })
  }

  private stopRefresh() {
    this.clear(this.refreshTimer)
    this.refreshTimer = null
    this.baseline = null
  }

  async refresh() {
    if (this.disposed || WAITING.has(this.state.refresh)) return
    this.set({ refresh: 'checking', cadenceUntil: null })
    const status = await this.read()
    if (this.disposed) return
    if (!status) {
      this.set({ refresh: this.state.failure === 'none' ? 'unconfirmed' : 'idle' })
      return
    }
    if (status.reader !== 'self' && status.mode === 'viewer') {
      this.set({ refresh: 'idle' })
      return
    }
    if (!status.can_refresh) {
      this.set({ refresh: 'cadence', cadenceUntil: status.next_allowed_at ?? null })
      return
    }
    this.baseline = { attempt: status.last_attempt?.at ?? null }
    this.refreshStarted = this.now()
    this.set({ refresh: 'waiting' })
    this.deps.post({ type: 'pub-data-refresh' })
    if (status.has_fetches) this.startProgress(LIVE.refreshDeadlineMs, false)
    const poll = () => {
      this.refreshTimer = this.later(() => {
        this.refreshTimer = null
        if (!this.baseline) return
        if (this.now() - this.refreshStarted >= LIVE.refreshDeadlineMs) {
          this.finish('unconfirmed')
          return
        }
        void this.read().then(() => {
          if (this.baseline) poll()
        })
      }, LIVE.refreshEveryMs)
    }
    poll()
  }

  private startProgress(span: number, fromHint: boolean) {
    const now = this.now()
    if (this.progressLoop) return
    if (fromHint && now < this.cooldownUntil) return
    this.progressLoop = true
    this.progressDeadline = now + span
    this.progressIdle = 0
    const tick = () => {
      if (this.now() >= this.progressDeadline || this.progressIdle >= 2) {
        this.progressLoop = false
        this.cooldownUntil = this.now() + LIVE.progressCooldownMs
        this.set({ progress: null })
        return
      }
      this.later(() => {
        if (!this.visible() || this.progressFlight || this.now() < this.pausedUntil) {
          tick()
          return
        }
        if (!this.budget.take()) {
          tick()
          return
        }
        this.progressFlight = true
        const controller = new AbortController()
        this.controllers.add(controller)
        this.deps
          .readProgress(controller.signal)
          .then((progress) => {
            this.progressIdle = progress.state === 'idle' ? this.progressIdle + 1 : 0
            this.set({ progress: progress.state === 'running' ? progress : null })
          })
          .catch((error: unknown) => {
            if (controller.signal.aborted) return
            if (error instanceof ApiError && error.status === 429) {
              this.pausedUntil = this.now() + this.backoff
              this.backoff = Math.min(this.backoff * 2, LIVE.backoffMaxMs)
            } else this.progressIdle += 1
          })
          .finally(() => {
            this.controllers.delete(controller)
            this.progressFlight = false
            if (!this.disposed) tick()
          })
      }, LIVE.progressEveryMs)
    }
    tick()
  }
}

const SOURCE_RE = /^[A-Za-z0-9_.:-]{1,128}$/

export function connectHref(sourceId: string | null | undefined): string | null {
  return sourceId && SOURCE_RE.test(sourceId)
    ? `/settings/connections?source=${encodeURIComponent(sourceId)}`
    : null
}

const EMAIL_RE = /^[^\s@<>"(),;:\\[\]]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$/

export function contactHref(email: string | null | undefined): string | null {
  return email && EMAIL_RE.test(email) ? `mailto:${email}` : null
}

function joinNames(names: string[]): string {
  if (names.length <= 1) return names[0] ?? ''
  return `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`
}

export function progressText(progress: DataProgress): string | null {
  if (progress.state !== 'running') return null
  if (progress.phase === 'computing') return 'Computing numbers…'
  const fetches = progress.fetches ?? []
  if (fetches.length === 0) return null
  const names: string[] = []
  const pending = new Set<string>()
  let received = 0
  let expected = 0
  let allKnown = true
  for (const f of fetches) {
    const name = f.source || 'the source'
    if (!names.includes(name)) names.push(name)
    if (f.state !== 'done' && f.state !== 'failed') pending.add(name)
    received += Number(f.pages_received) || 0
    if (typeof f.pages_expected === 'number') expected += f.pages_expected
    else allKnown = false
  }
  const finished = names.filter((n) => !pending.has(n)).length
  const pages = allKnown
    ? `${received} of ${pluralize(expected, 'page')}`
    : `${pluralize(received, 'page')} received`
  return `Fetching numbers from ${joinNames(names)}: ${finished} of ${pluralize(names.length, 'source')} done, ${pages}`
}
