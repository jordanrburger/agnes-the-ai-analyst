import { afterEach, beforeEach, describe, expect, expectTypeOf, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { components } from '../../api/schema'
import {
  isNetworkFailure,
  sheetApi,
  toBase64,
  type ApplyResult,
  type SheetChanges,
  type SheetPublished,
  type SheetWorkbook,
} from './api'
import { editorsLine, sheetEditState } from './sheetArtifact'
import {
  NOTICES,
  PublishAttempt,
  SheetSync,
  settleWithin,
  type RevisionPoint,
  type SheetModel,
  type SyncTransport,
} from './sheetSync'

const ENGINE = '0.9.1'
const EMPTY = new Uint8Array([0])

class FakeModel implements SheetModel {
  private queued: Uint8Array | null = null
  readonly applied: number[][] = []
  constructor(readonly bytes: Uint8Array) {}
  edit(...bytes: number[]) {
    this.queued = new Uint8Array(bytes)
  }
  flushSendQueue() {
    const out = this.queued ?? EMPTY
    this.queued = null
    return out
  }
  applyExternalDiffs(diffs: Uint8Array) {
    this.applied.push([...diffs])
  }
  getSelectedView() {
    return { sheet: 0, row: 3, column: 2 }
  }
  setSelectedSheet() {
    return undefined
  }
  setSelectedCell() {
    return undefined
  }
}

const workbook = (revision = 1, generation = 1, engineVersion = ENGINE): SheetWorkbook => ({
  bytes: new Uint8Array([revision]),
  revision,
  generation,
  engineVersion,
})

const applied = (revision: number, replayed = false): ApplyResult => ({
  revision,
  generation: 1,
  changed: [],
  changed_truncated: false,
  replayed,
})

const noChanges = async (since: number, generation: number): Promise<SheetChanges> => ({
  from_revision: since,
  to_revision: since,
  generation,
  engine_version: ENGINE,
  reload: false,
  diffs: [],
})

function setup(options: { expectedEngineVersion?: string } = {}) {
  const models: FakeModel[] = []
  const transport = {
    workbook: vi.fn<SyncTransport['workbook']>(async () => workbook()),
    apply: vi.fn<SyncTransport['apply']>(),
    changes: vi.fn<SyncTransport['changes']>(noChanges),
  }
  let id = 0
  const sync = new SheetSync({
    transport,
    createModel: (bytes) => {
      const model = new FakeModel(bytes)
      models.push(model)
      return model
    },
    engineVersion: ENGINE,
    expectedEngineVersion: options.expectedEngineVersion,
    readOnly: false,
    newMutationId: () => `m${++id}`,
  })
  return { sync, transport, models }
}

const stale = () =>
  new ApiError('stale', 409, [], { error: 'stale_revision', revision: 4, generation: 1 })

describe('sheet sync', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('saves a local edit against the revision it was made on', async () => {
    const { sync, transport, models } = setup()
    transport.apply.mockResolvedValueOnce(applied(2))
    await sync.start()
    models[0]!.edit(1, 2, 3)
    await vi.advanceTimersByTimeAsync(1000)
    expect(transport.apply).toHaveBeenCalledWith({
      base_revision: 1,
      generation: 1,
      engine_version: ENGINE,
      mutation_id: 'm1',
      diffs: toBase64(new Uint8Array([1, 2, 3])),
    })
    expect(sync.getSnapshot()).toMatchObject({ state: 'saved', revision: 2 })
    sync.stop()
  })

  it('retries a save whose answer was lost with the same body and accepts the replayed receipt', async () => {
    const { sync, transport, models } = setup()
    transport.apply
      .mockRejectedValueOnce(new TypeError('The network request failed.'))
      .mockResolvedValueOnce(applied(2, true))
      .mockResolvedValueOnce(applied(3))
    await sync.start()
    models[0]!.edit(7, 7)
    await vi.advanceTimersByTimeAsync(1000)
    expect(sync.getSnapshot().state).toBe('offline')
    await vi.advanceTimersByTimeAsync(1000)
    expect(transport.apply).toHaveBeenCalledTimes(2)
    expect(transport.apply.mock.calls[1]![0]).toEqual(transport.apply.mock.calls[0]![0])
    expect(sync.getSnapshot()).toMatchObject({ state: 'saved', revision: 2 })
    models[0]!.edit(8, 8)
    await vi.advanceTimersByTimeAsync(1000)
    expect(transport.apply.mock.calls[2]![0]).toMatchObject({ base_revision: 2, mutation_id: 'm2' })
    sync.stop()
  })

  it('resends the same body with the same mutation id while the server engine is behind', async () => {
    const { sync, transport, models } = setup()
    transport.apply
      .mockRejectedValueOnce(new ApiError('behind', 503, [], { error: 'sheet_engine_behind' }))
      .mockResolvedValueOnce(applied(2))
    await sync.start()
    models[0]!.edit(4, 2)
    await vi.advanceTimersByTimeAsync(1000)
    expect(sync.getSnapshot()).toMatchObject({ state: 'saving', notice: null })
    await vi.advanceTimersByTimeAsync(1000)
    expect(transport.apply).toHaveBeenCalledTimes(2)
    expect(transport.apply.mock.calls[1]![0]).toEqual(transport.apply.mock.calls[0]![0])
    expect(transport.apply.mock.calls[1]![0].mutation_id).toBe('m1')
    expect(sync.getSnapshot()).toMatchObject({ state: 'saved', revision: 2 })
    sync.stop()
  })

  it('drops the pending edit after a stale revision, reloads and tells the person', async () => {
    const { sync, transport, models } = setup()
    transport.apply.mockRejectedValueOnce(stale())
    transport.workbook.mockResolvedValueOnce(workbook()).mockResolvedValueOnce(workbook(4))
    await sync.start()
    models[0]!.edit(5, 5)
    await vi.advanceTimersByTimeAsync(1000)
    expect(transport.workbook).toHaveBeenCalledTimes(2)
    expect(models).toHaveLength(2)
    expect(sync.getSnapshot()).toMatchObject({
      state: 'conflict',
      notice: 'conflict',
      revision: 4,
      model: models[1],
    })
    expect(NOTICES.conflict).toBe('The sheet changed elsewhere; your last edit was not saved.')
    await vi.advanceTimersByTimeAsync(5000)
    expect(transport.apply).toHaveBeenCalledTimes(1)
    sync.stop()
  })

  it('does not poll while a save is in flight or local edits are waiting', async () => {
    const { sync, transport, models } = setup()
    let release: (result: ApplyResult) => void = () => undefined
    transport.apply.mockImplementationOnce(
      () => new Promise<ApplyResult>((resolve) => (release = resolve)),
    )
    await sync.start()
    models[0]!.edit(1, 1)
    await vi.advanceTimersByTimeAsync(1000)
    await vi.advanceTimersByTimeAsync(6000)
    expect(transport.changes).not.toHaveBeenCalled()
    release(applied(2))
    let revision = 2
    transport.apply.mockImplementation(async () => applied(++revision))
    for (let i = 0; i < 4; i += 1) {
      models[0]!.edit(2, i)
      await vi.advanceTimersByTimeAsync(1000)
    }
    expect(transport.changes).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1000)
    expect(transport.changes).toHaveBeenCalledWith(revision, 1)
    sync.stop()
  })

  it('reloads the workbook when the change log no longer covers the gap', async () => {
    const { sync, transport } = setup()
    transport.workbook.mockResolvedValueOnce(workbook()).mockResolvedValueOnce(workbook(7, 2))
    transport.changes.mockResolvedValueOnce({
      from_revision: 1,
      to_revision: 7,
      generation: 2,
      engine_version: ENGINE,
      reload: true,
      diffs: [],
    })
    await sync.start()
    await vi.advanceTimersByTimeAsync(3000)
    expect(transport.workbook).toHaveBeenCalledTimes(2)
    expect(sync.getSnapshot()).toMatchObject({
      state: 'saved',
      revision: 7,
      generation: 2,
      view: 2,
      notice: null,
    })
    sync.stop()
  })

  it('applies external diffs in order and remounts the widget', async () => {
    const { sync, transport, models } = setup()
    transport.changes.mockResolvedValueOnce({
      from_revision: 1,
      to_revision: 3,
      generation: 1,
      engine_version: ENGINE,
      reload: false,
      diffs: [toBase64(new Uint8Array([1, 1])), toBase64(new Uint8Array([2, 2]))],
    })
    await sync.start()
    await vi.advanceTimersByTimeAsync(3000)
    expect(models[0]!.applied).toEqual([
      [1, 1],
      [2, 2],
    ])
    expect(sync.getSnapshot()).toMatchObject({ revision: 3, view: 2, model: models[0] })
    sync.stop()
  })

  it('blocks editing when the draft was written by another engine version', async () => {
    const { sync, transport } = setup()
    transport.workbook.mockResolvedValue(workbook(1, 1, '0.9.2'))
    await sync.start()
    expect(sync.getSnapshot()).toMatchObject({ state: 'blocked', block: 'engine', model: null })
    await vi.advanceTimersByTimeAsync(10_000)
    expect(transport.apply).not.toHaveBeenCalled()
    expect(transport.changes).not.toHaveBeenCalled()
    await expect(sync.settle()).rejects.toMatchObject({ reason: 'blocked' })
    sync.stop()
  })

  it('does not even load the draft when this page was built for another engine', async () => {
    const { sync, transport } = setup({ expectedEngineVersion: '0.9.2' })
    await sync.start()
    expect(transport.workbook).not.toHaveBeenCalled()
    expect(sync.getSnapshot()).toMatchObject({ state: 'blocked', block: 'engine' })
    sync.stop()
  })

  it('settles by saving the last edit and waiting for its answer before a publish', async () => {
    const { sync, transport, models } = setup()
    transport.apply.mockResolvedValueOnce(applied(2))
    await sync.start()
    models[0]!.edit(4, 4)
    await expect(sync.settle()).resolves.toEqual({ revision: 2, generation: 1 })
    expect(transport.apply).toHaveBeenCalledTimes(1)
    sync.stop()
  })

  it('treats a poll answer of reload as a conflict when an edit was made while it was on its way', async () => {
    const { sync, transport, models } = setup()
    let answer: (changes: SheetChanges) => void = () => undefined
    let deliver: (next: SheetWorkbook) => void = () => undefined
    transport.changes.mockImplementationOnce(
      () => new Promise<SheetChanges>((resolve) => (answer = resolve)),
    )
    transport.workbook
      .mockResolvedValueOnce(workbook())
      .mockImplementationOnce(() => new Promise<SheetWorkbook>((resolve) => (deliver = resolve)))
    await sync.start()
    await vi.advanceTimersByTimeAsync(3000)
    expect(transport.changes).toHaveBeenCalledTimes(1)
    models[0]!.edit(6, 6)
    answer({
      from_revision: 1,
      to_revision: 5,
      generation: 2,
      engine_version: ENGINE,
      reload: true,
      diffs: [],
    })
    await vi.advanceTimersByTimeAsync(0)
    expect(sync.getSnapshot().reloading).toBe(true)
    deliver(workbook(5, 2))
    await vi.advanceTimersByTimeAsync(0)
    expect(sync.getSnapshot()).toMatchObject({
      state: 'conflict',
      notice: 'conflict',
      reloading: false,
      revision: 5,
      generation: 2,
      model: models[1],
    })
    expect(transport.apply).not.toHaveBeenCalled()
    sync.stop()
  })

  it('treats an edit made while the replacement workbook was loading as a conflict', async () => {
    const { sync, transport, models } = setup()
    let deliver: (next: SheetWorkbook) => void = () => undefined
    transport.workbook
      .mockResolvedValueOnce(workbook())
      .mockImplementationOnce(() => new Promise<SheetWorkbook>((resolve) => (deliver = resolve)))
    transport.changes.mockResolvedValueOnce({
      from_revision: 1,
      to_revision: 7,
      generation: 2,
      engine_version: ENGINE,
      reload: true,
      diffs: [],
    })
    await sync.start()
    await vi.advanceTimersByTimeAsync(3000)
    expect(sync.getSnapshot()).toMatchObject({ reloading: true, model: models[0] })
    models[0]!.edit(8, 8)
    deliver(workbook(7, 2))
    await vi.advanceTimersByTimeAsync(0)
    expect(sync.getSnapshot()).toMatchObject({
      state: 'conflict',
      notice: 'conflict',
      reloading: false,
      model: models[1],
    })
    await expect(sync.settle()).resolves.toEqual({ revision: 7, generation: 2 })
    expect(transport.apply).not.toHaveBeenCalled()
    sync.stop()
  })

  it('counts the sheet as unsaved from the moment of an edit until a save tick finds nothing left', async () => {
    const { sync, transport, models } = setup()
    let release: (result: ApplyResult) => void = () => undefined
    transport.apply.mockImplementationOnce(
      () => new Promise<ApplyResult>((resolve) => (release = resolve)),
    )
    await sync.start()
    expect(sync.unsaved()).toBe(false)
    sync.markDirty()
    models[0]!.edit(1, 1)
    expect(sync.unsaved()).toBe(true)
    await vi.advanceTimersByTimeAsync(1000)
    sync.markDirty()
    models[0]!.edit(2, 2)
    release(applied(2))
    await vi.advanceTimersByTimeAsync(0)
    expect(sync.getSnapshot().state).toBe('saved')
    expect(sync.unsaved()).toBe(true)
    transport.apply.mockResolvedValueOnce(applied(3))
    await vi.advanceTimersByTimeAsync(1000)
    expect(transport.apply).toHaveBeenCalledTimes(2)
    expect(sync.unsaved()).toBe(false)
    sync.markDirty()
    await vi.advanceTimersByTimeAsync(1000)
    expect(sync.unsaved()).toBe(false)
    sync.stop()
  })

  it('tells a download that the last edit is not saved when the save fails or takes too long', async () => {
    const { sync, transport, models } = setup()
    transport.apply.mockRejectedValue(new TypeError('The network request failed.'))
    await sync.start()
    models[0]!.edit(3, 3)
    const offline = settleWithin(sync.settle(), 5000)
    await vi.advanceTimersByTimeAsync(5000)
    await expect(offline).resolves.toBe(false)
    await expect(settleWithin(Promise.reject(new Error('refused')), 5000)).resolves.toBe(false)
    await expect(settleWithin(Promise.resolve(), 5000)).resolves.toBe(true)
    sync.stop()
  })
})

describe('publish attempt', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  const lost = () => new TypeError('The network request failed.')
  const inProgress = () => new ApiError('busy', 409, [], { error: 'publish_in_progress' })
  const published: SheetPublished = { version: 3, reader_visible: true, url: null }

  it('retries with the revision it first chose even after a newer revision was saved', async () => {
    const { sync, transport, models } = setup()
    transport.apply.mockResolvedValueOnce(applied(2))
    const send = vi
      .fn<(at: RevisionPoint) => Promise<SheetPublished>>()
      .mockRejectedValueOnce(lost())
      .mockRejectedValueOnce(inProgress())
      .mockResolvedValueOnce(published)
    await sync.start()
    const attempt = new PublishAttempt(sync, send)
    await expect(attempt.run()).rejects.toBeInstanceOf(TypeError)
    models[0]!.edit(9, 9)
    await vi.advanceTimersByTimeAsync(1000)
    expect(sync.getSnapshot().revision).toBe(2)
    await expect(attempt.run()).rejects.toBeInstanceOf(ApiError)
    await expect(attempt.run()).resolves.toEqual(published)
    expect(send.mock.calls.map(([at]) => at)).toEqual([
      { revision: 1, generation: 1 },
      { revision: 1, generation: 1 },
      { revision: 1, generation: 1 },
    ])
    expect(attempt.target()).toBeNull()
    sync.stop()
  })

  it('retries a frozen publish without settling newer edits first, even when that settlement would fail', async () => {
    const { sync, transport, models } = setup()
    transport.apply.mockRejectedValue(stale())
    const send = vi
      .fn<(at: RevisionPoint) => Promise<SheetPublished>>()
      .mockRejectedValueOnce(lost())
      .mockResolvedValueOnce(published)
    await sync.start()
    const attempt = new PublishAttempt(sync, send)
    await expect(attempt.run()).rejects.toBeInstanceOf(TypeError)
    models[0]!.edit(5, 5)
    await expect(attempt.run()).resolves.toEqual(published)
    expect(send.mock.calls.map(([at]) => at)).toEqual([
      { revision: 1, generation: 1 },
      { revision: 1, generation: 1 },
    ])
    expect(transport.apply).not.toHaveBeenCalled()
    expect(attempt.target()).toBeNull()
    sync.stop()
  })

  it('keeps the frozen pair when a retry could not be sent at all', async () => {
    const { sync, transport } = setup()
    const send = vi
      .fn<(at: RevisionPoint) => Promise<SheetPublished>>()
      .mockRejectedValueOnce(lost())
      .mockResolvedValueOnce(published)
    await sync.start()
    const attempt = new PublishAttempt(sync, send)
    await expect(attempt.run()).rejects.toBeInstanceOf(TypeError)
    transport.workbook.mockResolvedValueOnce(workbook(1, 1, '0.9.2'))
    await sync.retry()
    await expect(attempt.run()).rejects.toMatchObject({ reason: 'blocked' })
    expect(send).toHaveBeenCalledTimes(1)
    expect(attempt.target()).toEqual({ revision: 1, generation: 1 })
    sync.stop()
    await expect(attempt.run()).rejects.toMatchObject({ reason: 'stopped' })
    expect(send).toHaveBeenCalledTimes(1)
    expect(attempt.target()).toEqual({ revision: 1, generation: 1 })
  })

  it('lets only one of a settled hold and a frozen-pair hold send at a time', async () => {
    const { sync } = setup()
    await sync.start()
    let inFlight = 0
    let most = 0
    const request = (label: string) => async () => {
      inFlight += 1
      most = Math.max(most, inFlight)
      await new Promise((resolve) => setTimeout(resolve, 100))
      inFlight -= 1
      return label
    }
    const settled = sync.hold(request('settled'), 'keep')
    const frozen = sync.holdAt({ revision: 1, generation: 1 }, request('frozen'))
    await vi.advanceTimersByTimeAsync(300)
    await expect(Promise.all([settled, frozen])).resolves.toEqual(['settled', 'frozen'])
    expect(most).toBe(1)
    expect(inFlight).toBe(0)
    sync.stop()
  })

  it('chooses the newest saved revision again once a publish was refused for good', async () => {
    const { sync, transport, models } = setup()
    transport.apply.mockResolvedValueOnce(applied(2))
    const send = vi
      .fn<(at: RevisionPoint) => Promise<SheetPublished>>()
      .mockRejectedValueOnce(
        new ApiError('behind', 409, [], { error: 'base_not_head', latest_version: 4 }),
      )
      .mockResolvedValueOnce(published)
    await sync.start()
    const attempt = new PublishAttempt(sync, send)
    await expect(attempt.run()).rejects.toBeInstanceOf(ApiError)
    expect(attempt.target()).toBeNull()
    models[0]!.edit(9, 9)
    await attempt.run()
    expect(send.mock.calls[1]![0]).toEqual({ revision: 2, generation: 1 })
    sync.stop()
  })
})

describe('sheet api deadline', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  const stalled = (status: number, headers: Record<string, string> = {}) =>
    ({
      ok: status < 400,
      status,
      statusText: '',
      headers: new Headers(headers),
      json: () => new Promise(() => undefined),
      arrayBuffer: () => new Promise(() => undefined),
    }) as unknown as Response

  async function outcomeOf(promise: Promise<unknown>): Promise<unknown> {
    let outcome: unknown = 'pending'
    promise.then(
      () => {
        outcome = 'answered'
      },
      (error: unknown) => {
        outcome = error
      },
    )
    await vi.advanceTimersByTimeAsync(30_000)
    return outcome
  }

  it('treats a response body that never arrives as a lost response', async () => {
    const headers = {
      'X-Sheet-Revision': '1',
      'X-Sheet-Generation': '1',
      'X-Sheet-Engine-Version': ENGINE,
    }
    const cases = [
      () => sheetApi('csrf', async () => stalled(200)).changes('a', 1, 1),
      () =>
        sheetApi('csrf', async () => stalled(409)).apply('a', {
          base_revision: 1,
          generation: 1,
          engine_version: ENGINE,
          mutation_id: 'm1',
          diffs: '',
        }),
      () => sheetApi('csrf', async () => stalled(200, headers)).workbook('a'),
    ]
    for (const call of cases) {
      const outcome = await outcomeOf(call())
      expect(outcome).toBeInstanceOf(TypeError)
      expect(isNetworkFailure(outcome)).toBe(true)
    }
  })
})

describe('sheet response types', () => {
  it('match what the server declares', () => {
    expectTypeOf<ApplyResult>().toEqualTypeOf<components['schemas']['SheetApplied']>()
    expectTypeOf<SheetPublished>().toEqualTypeOf<components['schemas']['SheetPublished']>()
  })
})

describe('sheet access', () => {
  it('names how many more people may edit when the people list is partial', () => {
    expect(editorsLine({ names: ['Ann'], unlisted: 2 })).toBe('Ann and up to 2 more')
    expect(editorsLine({ names: ['Ann', 'Bo', 'Cy', 'Di'], unlisted: 0 })).toBe(
      'Ann, Bo, Cy and 1 more',
    )
    expect(editorsLine({ names: ['Ann', 'Bo', 'Cy', 'Di'], unlisted: 3 })).toBe(
      'Ann, Bo, Cy and up to 4 more',
    )
    expect(editorsLine({ names: ['Ann'], unlisted: 0 })).toBe('Ann')
  })

  it('follows the edit entry the server sends, not the artifact status', () => {
    const open = { trashed: false, switchedOff: false }
    expect(sheetEditState({ ...open, entry: { state: 'edit', route: 'sheet' } })).toEqual({
      readOnly: false,
      reason: null,
    })
    expect(sheetEditState({ ...open, entry: { state: 'final', route: 'sheet' } })).toEqual({
      readOnly: true,
      reason: 'This artifact is final, so its sheet is read-only.',
    })
    expect(sheetEditState({ ...open, entry: null }).readOnly).toBe(true)
    expect(
      sheetEditState({
        trashed: true,
        switchedOff: false,
        entry: { state: 'edit', route: 'sheet' },
      }).readOnly,
    ).toBe(true)
  })
})
