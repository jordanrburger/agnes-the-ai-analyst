import {
  errorBody,
  errorCode,
  isNetworkError,
  isTransient,
  isUpgrading,
  readableError,
  retryAfterSeconds,
  stillUnreachable,
  unreachableStatus,
  updatingStatus,
  type Draft,
} from './api'
import { currentBrand } from '../../brand'

export type SaveState = 'saved' | 'unsaved' | 'saving' | 'offline' | 'failed' | 'conflict'

export interface SaveStatus {
  state: SaveState
  message?: string
  currentRevision?: number
}

export type FlushResult = 'saved' | 'offline' | 'failed' | 'conflict'

export function digest(draft: Draft): string {
  const text = JSON.stringify([draft.title, draft.markdown])
  let h1 = 0xdeadbeef
  let h2 = 0x41c6ce57
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i)
    h1 = Math.imul(h1 ^ code, 2654435761)
    h2 = Math.imul(h2 ^ code, 1597334677)
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909)
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909)
  return `${(h2 >>> 0).toString(16)}${(h1 >>> 0).toString(16)}:${text.length}`
}

export interface AutosaverOptions {
  read: () => Draft
  save: (draft: Draft, expectedRevision: number) => Promise<{ revision: number }>
  revision: number
  acknowledged: string
  onStatus: (status: SaveStatus) => void
  onAcknowledged: (draft: Draft, revision: number, key: string) => void
  onRecovered?: () => void
  validate?: (draft: Draft) => string | null
  salvage?: (draft: Draft) => Draft | null
  suspended?: () => boolean
  debounceMs?: number
  retryMs?: number
}

const OUTAGE_WARNING_MS = 120_000

export function newestFitting<T, R>(
  trail: readonly T[],
  fits: (item: T) => R | null,
  limit = 20,
): { index: number; value: R } | null {
  const tried = (index: number) => {
    const item = trail[index]
    if (item === undefined) return null
    const value = fits(item)
    return value === null ? null : { index, value }
  }
  const last = Math.max(0, trail.length - limit)
  for (let index = trail.length - 1; index >= last; index -= 1) {
    const found = tried(index)
    if (found) return found
  }
  return last > 0 ? tried(0) : null
}

export class Autosaver {
  private revisionNow: number
  private ackKey: string
  private timer: ReturnType<typeof setTimeout> | null = null
  private holdUntil = 0
  private outageSince: number | null = null
  private running: Promise<FlushResult> | null = null
  private stopped = false
  private blocked = false
  private lastResult: FlushResult = 'saved'
  private contention = 0
  private interrupted = false

  constructor(private readonly options: AutosaverOptions) {
    this.revisionNow = options.revision
    this.ackKey = options.acknowledged
  }

  get revision(): number {
    return this.revisionNow
  }

  get acknowledged(): string {
    return this.ackKey
  }

  touch(): void {
    if (this.stopped) return
    if (this.blocked) {
      this.options.onStatus({ state: 'conflict' })
      return
    }
    if (this.options.suspended?.()) {
      this.clearTimers()
      this.options.onStatus({ state: 'unsaved' })
      return
    }
    if (Date.now() < this.holdUntil) return
    if (!this.running) this.options.onStatus({ state: 'unsaved' })
    this.schedule(this.options.debounceMs ?? 1500)
  }

  async flush(): Promise<FlushResult> {
    this.clearTimers()
    if (this.blocked) return 'conflict'
    return this.run()
  }

  resume(): void {
    if (this.stopped || this.blocked) return
    if (digest(this.options.read()) !== this.ackKey) {
      this.touch()
      return
    }
    this.lastResult = 'saved'
    this.options.onStatus({ state: 'saved' })
  }

  markConflict(): void {
    this.clearTimers()
    this.blocked = true
    this.options.onStatus({ state: 'conflict' })
  }

  resolve(revision: number, acknowledged?: string): void {
    this.revisionNow = revision
    if (acknowledged !== undefined) this.ackKey = acknowledged
    this.blocked = false
  }

  dispose(): void {
    this.stopped = true
    this.clearTimers()
  }

  private clearTimers(): void {
    if (this.timer) clearTimeout(this.timer)
    this.timer = null
    this.holdUntil = 0
  }

  private schedule(ms: number): void {
    if (this.timer) clearTimeout(this.timer)
    this.timer = setTimeout(() => {
      this.timer = null
      void this.run()
    }, ms)
  }

  private hold(ms: number): void {
    this.holdUntil = Date.now() + ms
    this.schedule(ms)
  }

  private run(): Promise<FlushResult> {
    if (this.stopped || this.blocked) return Promise.resolve(this.lastResult)
    if (this.options.suspended?.()) {
      this.clearTimers()
      return Promise.resolve(digest(this.options.read()) === this.ackKey ? 'saved' : 'failed')
    }
    if (this.running) return this.running
    this.running = this.loop().finally(() => {
      this.running = null
    })
    return this.running
  }

  private async loop(): Promise<FlushResult> {
    for (;;) {
      if (this.stopped) return this.lastResult
      const draft = this.options.read()
      const key = digest(draft)
      if (this.options.suspended?.()) {
        if (key === this.ackKey) {
          this.lastResult = 'saved'
          this.options.onStatus({ state: 'saved' })
          return 'saved'
        }
        this.options.onStatus({ state: 'unsaved' })
        return 'failed'
      }
      if (key === this.ackKey) {
        this.options.onStatus({ state: 'saved' })
        this.lastResult = 'saved'
        return 'saved'
      }
      const problem = this.options.validate?.(draft) ?? null
      if (problem) {
        const kept = this.options.salvage?.(draft) ?? null
        const keptKey = kept ? digest(kept) : this.ackKey
        if (kept && keptKey !== this.ackKey) {
          this.options.onStatus({ state: 'saving' })
          try {
            const saved = await this.options.save(kept, this.revisionNow)
            this.revisionNow = saved.revision
            this.ackKey = keptKey
            this.options.onAcknowledged(kept, saved.revision, keptKey)
          } catch (error) {
            return this.failed(error)
          }
        }
        this.lastResult = 'failed'
        this.options.onStatus({ state: 'failed', message: problem })
        return 'failed'
      }
      this.options.onStatus({ state: 'saving' })
      try {
        const saved = await this.options.save(draft, this.revisionNow)
        this.revisionNow = saved.revision
        this.ackKey = key
        this.contention = 0
        this.outageSince = null
        this.holdUntil = 0
        if (this.interrupted) {
          this.interrupted = false
          this.options.onRecovered?.()
        }
        this.options.onAcknowledged(draft, saved.revision, key)
      } catch (error) {
        return this.failed(error)
      }
    }
  }

  private failed(error: unknown): FlushResult {
    if (errorCode(error) === 'stale_revision') {
      this.clearTimers()
      this.blocked = true
      this.lastResult = 'conflict'
      this.options.onStatus({
        state: 'conflict',
        currentRevision: errorBody(error).current_revision,
      })
      return 'conflict'
    }
    if (errorCode(error) === 'document_publishing') {
      this.lastResult = 'offline'
      this.options.onStatus({ state: 'unsaved', message: 'Waiting for the publish to finish' })
      const delay = Math.min(
        (this.options.retryMs ?? 5000) * 2 ** this.contention,
        (this.options.retryMs ?? 5000) * 6,
      )
      this.contention += 1
      this.hold(delay)
      return 'offline'
    }
    if (isTransient(error)) {
      this.interrupted = true
      this.lastResult = 'offline'
      const since = this.outageSince ?? Date.now()
      this.outageSince = since
      if (Date.now() - since >= OUTAGE_WARNING_MS)
        this.options.onStatus({ state: 'offline', message: stillUnreachable(currentBrand().full) })
      else
        this.options.onStatus({
          state: 'unsaved',
          message: isUpgrading(error)
            ? updatingStatus(currentBrand().full)
            : unreachableStatus(currentBrand().full),
        })
      this.hold(retryAfterSeconds(error) * 1000)
      return 'offline'
    }
    if (isNetworkError(error)) {
      this.interrupted = true
      this.lastResult = 'offline'
      const since = this.outageSince ?? Date.now()
      this.outageSince = since
      if (Date.now() - since >= OUTAGE_WARNING_MS)
        this.options.onStatus({ state: 'offline', message: stillUnreachable(currentBrand().full) })
      else this.options.onStatus({ state: 'offline' })
      this.hold(this.options.retryMs ?? 5000)
      return 'offline'
    }
    this.lastResult = 'failed'
    const message = readableError(error, 'Could not save')
    this.options.onStatus({ state: 'failed', message })
    return 'failed'
  }
}
