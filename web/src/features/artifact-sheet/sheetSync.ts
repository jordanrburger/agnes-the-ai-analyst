import { ApiError } from '../../api/errors'
import {
  fromBase64,
  isNetworkFailure,
  sheetErrorCode,
  toBase64,
  type ApplyBody,
  type ApplyResult,
  type SheetChanges,
  type SheetWorkbook,
} from './api'

export interface SelectedView {
  sheet: number
  row: number
  column: number
}

export interface SheetModel {
  flushSendQueue(): Uint8Array
  applyExternalDiffs(diffs: Uint8Array): void
  getSelectedView(): SelectedView
  setSelectedSheet(sheet: number): void
  setSelectedCell(row: number, column: number): void
}

export interface SyncTransport {
  workbook(): Promise<SheetWorkbook>
  apply(body: ApplyBody): Promise<ApplyResult>
  changes(since: number, generation: number): Promise<SheetChanges>
}

export interface SyncClock {
  setInterval(fn: () => void, ms: number): unknown
  clearInterval(handle: unknown): void
  now(): number
}

export type SaveState =
  | 'loading'
  | 'saved'
  | 'saving'
  | 'conflict'
  | 'offline'
  | 'blocked'
  | 'failed'

export type BlockReason = 'engine' | 'no_access'

export type NoticeKind = 'conflict' | 'refused' | 'disabled' | 'no_access'

export const NOTICES: Record<NoticeKind, string> = {
  conflict: 'The sheet changed elsewhere; your last edit was not saved.',
  refused: 'Your last edit was not saved.',
  disabled: 'Editing sheets was turned off on this instance. Your last edit was not saved.',
  no_access: 'You can no longer edit this sheet. Your last edit was not saved.',
}

export interface SyncSnapshot<M extends SheetModel> {
  state: SaveState
  model: M | null
  view: number
  revision: number
  generation: number
  readOnly: boolean
  reloading: boolean
  block: BlockReason | null
  notice: NoticeKind | null
  error: unknown
}

export interface SheetSyncOptions<M extends SheetModel> {
  transport: SyncTransport
  createModel: (bytes: Uint8Array) => M
  engineVersion: string
  expectedEngineVersion?: string | null
  readOnly: boolean
  repaint?: () => boolean
  newMutationId?: () => string
  clock?: SyncClock
  saveEveryMs?: number
  pollEveryMs?: number
  maxBackoffMs?: number
}

export interface RevisionPoint {
  revision: number
  generation: number
}

export interface SyncHolder {
  hold<T>(operation: (at: RevisionPoint) => Promise<T>, after: 'reload' | 'keep'): Promise<T>
  holdAt<T>(at: RevisionPoint, operation: (at: RevisionPoint) => Promise<T>): Promise<T>
}

export class SyncInterrupted extends Error {
  constructor(readonly reason: 'conflict' | 'blocked' | 'stopped') {
    super(reason === 'conflict' ? NOTICES.conflict : 'The sheet cannot be saved right now.')
    this.name = 'SyncInterrupted'
  }
}

type ReloadReason = 'initial' | 'external' | 'replaced' | NoticeKind

const CONFLICT_CODES: ReadonlySet<string> = new Set([
  'stale_revision',
  'stale_generation',
  'generation_mismatch',
  'engine_version_mismatch',
])

const TRANSIENT_STATUSES: ReadonlySet<number> = new Set([408, 429, 502, 503, 504])

const NOTICE_OF: Partial<Record<ReloadReason, NoticeKind>> = {
  conflict: 'conflict',
  refused: 'refused',
  disabled: 'disabled',
  no_access: 'no_access',
}

const systemClock: SyncClock = {
  setInterval: (fn, ms) => globalThis.setInterval(fn, ms),
  clearInterval: (handle) => globalThis.clearInterval(handle as ReturnType<typeof setInterval>),
  now: () => Date.now(),
}

export function hasDiffs(diffs: Uint8Array): boolean {
  return diffs.length > 1
}

export function refreshInPlace(handle: unknown): boolean {
  const refresh = (handle as { refresh?: unknown } | null)?.refresh
  if (typeof refresh !== 'function') return false
  refresh.call(handle)
  return true
}

export function isConflict(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 409 &&
    CONFLICT_CODES.has(sheetErrorCode(error) ?? '')
  )
}

function isTransient(error: unknown): boolean {
  return (
    isNetworkFailure(error) || (error instanceof ApiError && TRANSIENT_STATUSES.has(error.status))
  )
}

export function keepsPublishTarget(error: unknown): boolean {
  if (error instanceof SyncInterrupted) return true
  return isTransient(error) || sheetErrorCode(error) === 'publish_in_progress'
}

export function settleWithin(promise: Promise<unknown>, ms: number): Promise<boolean> {
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve(false), ms)
    promise.then(
      () => {
        clearTimeout(timer)
        resolve(true)
      },
      () => {
        clearTimeout(timer)
        resolve(false)
      },
    )
  })
}

export class PublishAttempt<T> {
  private frozen: RevisionPoint | null = null

  constructor(
    private readonly sync: SyncHolder,
    private readonly send: (at: RevisionPoint) => Promise<T>,
  ) {}

  target(): RevisionPoint | null {
    return this.frozen
  }

  forget(): void {
    this.frozen = null
  }

  async run(): Promise<T> {
    const frozen = this.frozen
    try {
      const result = frozen
        ? await this.sync.holdAt(frozen, this.send)
        : await this.sync.hold((at) => {
            this.frozen = at
            return this.send(at)
          }, 'keep')
      this.frozen = null
      return result
    } catch (error) {
      if (!keepsPublishTarget(error)) this.frozen = null
      throw error
    }
  }
}

function isGone(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 403 || error.status === 404)
}

function selectionOf(model: SheetModel | null): SelectedView | null {
  if (!model) return null
  try {
    return model.getSelectedView()
  } catch {
    return null
  }
}

function restoreSelection(model: SheetModel, view: SelectedView | null): void {
  if (!view) return
  try {
    model.setSelectedSheet(view.sheet)
    model.setSelectedCell(view.row, view.column)
  } catch {
    return
  }
}

export class SheetSync<M extends SheetModel> {
  private snapshot: SyncSnapshot<M>
  private readonly listeners = new Set<() => void>()
  private waiters: (() => void)[] = []
  private readonly clock: SyncClock
  private readonly saveEveryMs: number
  private readonly pollEveryMs: number
  private readonly maxBackoffMs: number
  private readonly newMutationId: () => string
  private readonly repaint: () => boolean
  private timer: unknown = null
  private busy = false
  private started = false
  private stopped = false
  private pending: ApplyBody | null = null
  private attempts = 0
  private retryAt = 0
  private lastPoll = 0
  private reloadDue: ReloadReason | null = null
  private conflicts = 0
  private dirty = false

  constructor(private readonly options: SheetSyncOptions<M>) {
    this.clock = options.clock ?? systemClock
    this.saveEveryMs = options.saveEveryMs ?? 1000
    this.pollEveryMs = options.pollEveryMs ?? 3000
    this.maxBackoffMs = options.maxBackoffMs ?? 30_000
    this.newMutationId = options.newMutationId ?? (() => crypto.randomUUID())
    this.repaint = options.repaint ?? (() => false)
    this.snapshot = {
      state: 'loading',
      model: null,
      view: 0,
      revision: 0,
      generation: 0,
      readOnly: options.readOnly,
      reloading: false,
      block: null,
      notice: null,
      error: null,
    }
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  readonly getSnapshot = (): SyncSnapshot<M> => this.snapshot

  async start(): Promise<void> {
    this.stopped = false
    if (this.started) {
      this.run()
      return
    }
    this.started = true
    const expected = this.options.expectedEngineVersion
    if (expected && expected !== this.options.engineVersion) {
      this.set({ state: 'blocked', block: 'engine' })
      return
    }
    this.run()
    await this.exclusive(() => this.reload('initial'))
  }

  private run(): void {
    if (this.timer === null) {
      this.timer = this.clock.setInterval(() => void this.step(), this.saveEveryMs)
    }
  }

  stop(): void {
    this.stopped = true
    if (this.timer !== null) this.clock.clearInterval(this.timer)
    this.timer = null
    this.emit()
  }

  setReadOnly(readOnly: boolean): void {
    if (this.snapshot.readOnly !== readOnly) this.set({ readOnly })
  }

  markDirty(): void {
    if (!this.snapshot.readOnly) this.dirty = true
  }

  unsaved(): boolean {
    return this.dirty || this.pending !== null || this.snapshot.state === 'saving'
  }

  dismissNotice(): void {
    this.set({ notice: null, error: null })
  }

  async retry(): Promise<void> {
    if (this.busy || this.snapshot.block) return
    await this.exclusive(() => this.reload(this.reloadDue ?? 'external'))
  }

  settle(): Promise<RevisionPoint> {
    return this.settled(false)
  }

  private async settled(claim: boolean): Promise<RevisionPoint> {
    const conflicts = this.conflicts
    for (;;) {
      if (this.stopped) throw new SyncInterrupted('stopped')
      if (this.snapshot.block) throw new SyncInterrupted('blocked')
      if (this.conflicts !== conflicts) throw new SyncInterrupted('conflict')
      const model = this.snapshot.model
      if (!this.busy && !this.reloadDue && model) {
        const waiting = this.pending !== null || this.queue(model)
        if (!waiting) {
          if (claim) this.busy = true
          return { revision: this.snapshot.revision, generation: this.snapshot.generation }
        }
        if (this.attempts === 0 || this.clock.now() >= this.retryAt) {
          await this.exclusive(() => this.save())
          continue
        }
      }
      await this.next()
    }
  }

  async holdAt<T>(at: RevisionPoint, operation: (at: RevisionPoint) => Promise<T>): Promise<T> {
    for (;;) {
      if (this.stopped) throw new SyncInterrupted('stopped')
      if (this.snapshot.block) throw new SyncInterrupted('blocked')
      if (!this.busy) break
      await this.next()
    }
    this.busy = true
    try {
      return await operation(at)
    } finally {
      this.busy = false
      this.emit()
    }
  }

  async hold<T>(
    operation: (at: { revision: number; generation: number }) => Promise<T>,
    after: 'reload' | 'keep',
  ): Promise<T> {
    const at = await this.settled(true)
    try {
      const result = await operation(at)
      if (after === 'reload') await this.reload('replaced')
      return result
    } catch (error) {
      if (isConflict(error)) {
        this.conflicts += 1
        await this.reload('conflict')
      }
      throw error
    } finally {
      this.busy = false
      this.emit()
    }
  }

  private async step(): Promise<void> {
    if (this.stopped || this.busy || this.snapshot.block) return
    if (this.reloadDue) {
      const reason = this.reloadDue
      await this.exclusive(() => this.reload(reason))
      return
    }
    const model = this.snapshot.model
    if (!model) return
    if (this.pending) {
      if (this.clock.now() >= this.retryAt) await this.exclusive(() => this.save())
      return
    }
    if (this.queue(model)) {
      await this.exclusive(() => this.save())
      return
    }
    if (this.clock.now() - this.lastPoll >= this.pollEveryMs)
      await this.exclusive(() => this.poll())
  }

  private queue(model: M): boolean {
    const diffs = model.flushSendQueue()
    this.dirty = false
    if (!hasDiffs(diffs) || this.snapshot.readOnly) return false
    this.pending = {
      base_revision: this.snapshot.revision,
      generation: this.snapshot.generation,
      engine_version: this.options.engineVersion,
      mutation_id: this.newMutationId(),
      diffs: toBase64(diffs),
    }
    this.attempts = 0
    this.retryAt = 0
    return true
  }

  private async save(): Promise<void> {
    const body = this.pending
    if (!body) return
    if (this.snapshot.state !== 'offline') this.set({ state: 'saving' })
    try {
      const result = await this.options.transport.apply(body)
      if (this.pending !== body) return
      this.pending = null
      this.attempts = 0
      this.set({
        state: 'saved',
        revision: result.revision,
        generation: result.generation,
        error: null,
      })
    } catch (error) {
      await this.refused(error)
    }
  }

  private async refused(error: unknown): Promise<void> {
    if (isTransient(error)) {
      this.attempts += 1
      this.retryAt =
        this.clock.now() + Math.min(this.saveEveryMs * 2 ** (this.attempts - 1), this.maxBackoffMs)
      this.set({ state: isNetworkFailure(error) ? 'offline' : 'saving', error })
      return
    }
    this.pending = null
    this.attempts = 0
    this.conflicts += 1
    if (isConflict(error)) {
      await this.reload('conflict')
      return
    }
    if (sheetErrorCode(error) === 'artifact_sheets_disabled') {
      this.set({ readOnly: true })
      await this.reload('disabled')
      return
    }
    if (isGone(error)) {
      this.set({ readOnly: true })
      await this.reload('no_access')
      return
    }
    await this.reload('refused', error)
  }

  private async poll(): Promise<void> {
    this.lastPoll = this.clock.now()
    const { revision, generation } = this.snapshot
    let changes: SheetChanges
    try {
      changes = await this.options.transport.changes(revision, generation)
    } catch (error) {
      if (isNetworkFailure(error)) {
        if (!this.pending) this.set({ state: 'offline', error })
      } else if (isGone(error)) {
        this.set({ state: 'blocked', block: 'no_access', readOnly: true, error })
      }
      return
    }
    const model = this.snapshot.model
    if (!model || this.snapshot.revision !== revision || this.snapshot.generation !== generation) {
      return
    }
    const stale =
      changes.reload ||
      changes.generation !== generation ||
      changes.engine_version !== this.options.engineVersion ||
      (changes.diffs.length > 0 && changes.from_revision !== revision)
    if (stale) {
      await this.reload('external')
      return
    }
    if (this.snapshot.state === 'offline') this.set({ state: 'saved', error: null })
    if (changes.diffs.length === 0) return
    if (hasDiffs(model.flushSendQueue()) && !this.snapshot.readOnly) {
      this.conflicts += 1
      await this.reload('conflict')
      return
    }
    try {
      for (const diff of changes.diffs) model.applyExternalDiffs(fromBase64(diff))
      model.flushSendQueue()
    } catch {
      await this.reload('external')
      return
    }
    this.set({
      revision: changes.to_revision,
      view: this.repaint() ? this.snapshot.view : this.snapshot.view + 1,
    })
  }

  private drain(model: M | null): boolean {
    if (!model) return false
    return hasDiffs(model.flushSendQueue()) && !this.snapshot.readOnly
  }

  private lose(reason: ReloadReason, lost: boolean): ReloadReason {
    if (!lost) return reason
    this.conflicts += 1
    return reason === 'external' || reason === 'replaced' ? 'conflict' : reason
  }

  private async reload(reason: ReloadReason, cause: unknown = null): Promise<void> {
    this.pending = null
    this.attempts = 0
    const previous = this.snapshot.model
    const selection = selectionOf(previous)
    const lostBefore = this.drain(previous)
    this.set({ reloading: previous !== null })
    let workbook: SheetWorkbook
    try {
      workbook = await this.options.transport.workbook()
    } catch (error) {
      const due = this.lose(reason, this.drain(previous) || lostBefore)
      if (isGone(error)) {
        this.reloadDue = null
        this.set({
          state: 'blocked',
          block: 'no_access',
          model: null,
          readOnly: true,
          reloading: false,
          error,
        })
        return
      }
      this.reloadDue = due
      this.set({ state: isNetworkFailure(error) ? 'offline' : 'failed', error })
      return
    }
    this.reloadDue = null
    const settled = this.lose(reason, this.drain(previous) || lostBefore)
    this.dirty = false
    if (workbook.engineVersion !== this.options.engineVersion) {
      this.set({ state: 'blocked', block: 'engine', model: null, reloading: false, error: null })
      return
    }
    let model: M
    try {
      model = this.options.createModel(workbook.bytes)
    } catch (error) {
      this.set({ state: 'failed', model: null, reloading: false, error })
      return
    }
    restoreSelection(model, selection)
    this.lastPoll = this.clock.now()
    const notice = NOTICE_OF[settled] ?? this.snapshot.notice
    this.set({
      model,
      view: this.snapshot.view + 1,
      revision: workbook.revision,
      generation: workbook.generation,
      reloading: false,
      state: settled === 'conflict' ? 'conflict' : 'saved',
      notice,
      error: settled === 'refused' ? cause : null,
    })
  }

  private async exclusive(work: () => Promise<void>): Promise<void> {
    this.busy = true
    try {
      await work()
    } finally {
      this.busy = false
      this.emit()
    }
  }

  private next(): Promise<void> {
    return new Promise((resolve) => this.waiters.push(resolve))
  }

  private set(patch: Partial<SyncSnapshot<M>>): void {
    this.snapshot = { ...this.snapshot, ...patch }
    this.emit()
  }

  private emit(): void {
    const waiters = this.waiters
    this.waiters = []
    waiters.forEach((resolve) => resolve())
    this.listeners.forEach((listener) => listener())
  }
}
