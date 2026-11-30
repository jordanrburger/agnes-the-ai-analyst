import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query'
import { act, fireEvent, render, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { TASK_WAITING_END } from '../../patterns/statusWords'
import { toast } from '../../patterns/toast'
import { RunCard } from '../agent-conversation/RunCard'
import type { chatApi } from './api'
import type { TranscriptItem } from './model'
import { RUN_PENDING_GIVE_UP_MS, RUN_POLL_MS, type RunRow } from './runCards'
import { historyToMessage } from './transcriptReducer'
import { useRunCards } from './useRunCards'

const run = (runId: string): RunRow => ({
  run_id: runId,
  status: 'succeeded',
  live: false,
  run_now: false,
  files: [],
  can_cancel: false,
  cancel_requested: false,
  report_kind: 'findings',
  schedule_id: 'schedule-1',
  moment: '2026-11-03T09:00:00Z',
})

const setup = (
  agentRuns = vi.fn(async (_agent: string, _session: string | null) => ({
    items: [run('run_1')],
    live: true,
  })),
) => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const props = {
    client: { agentRuns } as unknown as ReturnType<typeof chatApi>,
    agentRef: 'agent-1',
    scheduleAgent: null as string | null,
    sessionId: 'chat-1',
    live: true,
    admin: false,
    transcript: [] as TranscriptItem[],
    turnInFlight: true,
    detailRun: null as RunRow | null,
    reconcile: vi.fn(async (_id: string) => true),
    onAsk: vi.fn(),
    onDetails: vi.fn(),
    onMissing: vi.fn(),
    onOpenConversation: vi.fn(),
  }
  const hook = renderHook((value) => useRunCards(value), { initialProps: props, wrapper })
  return { hook, props, agentRuns, queryClient }
}

const flush = () =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(1)
  })

beforeEach(() => {
  vi.useFakeTimers()
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
  focusManager.setFocused(true)
})

afterEach(() => {
  focusManager.setFocused(undefined)
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('useRunCards', () => {
  it('lets the waiting run detail collapse and expand through its rendered control', async () => {
    const item: RunRow = {
      ...run('run_1'),
      end_reason: TASK_WAITING_END,
      schedule_name: 'Weekly report',
    }
    const { props, queryClient } = setup()
    const Harness = () => {
      const { detail } = useRunCards({ ...props, detailRun: item })
      return detail ? <RunCard card={detail.card} on={detail.handlers} /> : null
    }
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    )
    const view = render(<Harness />, { wrapper })
    await flush()
    const toggle = view.getByRole('button', { name: /Weekly report/ })
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    act(() => void fireEvent.click(toggle))
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    act(() => void fireEvent.click(toggle))
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    view.unmount()
    queryClient.clear()
  })

  it('reads runs by the agent id and starts Run again by its slug', async () => {
    const item = { ...run('run_1'), status: 'failed' }
    const agentRuns = vi.fn(async () => ({ items: [item], live: true }))
    const { hook, props } = setup(agentRuns)
    const runNow = vi.fn(async () => ({}))
    hook.rerender({
      ...props,
      client: { ...props.client, runNow } as unknown as ReturnType<typeof chatApi>,
      scheduleAgent: 'close-checker',
    })
    await flush()
    expect(agentRuns).toHaveBeenCalledWith('agent-1', 'chat-1')
    await act(async () => hook.result.current.views[0]!.handlers.onRunAgain(item))
    expect(runNow).toHaveBeenCalledWith('close-checker', 'schedule-1')
  })

  it('shares Stop and its pending state between a run detail and the conversation card', async () => {
    const item = { ...run('run_1'), status: 'running', live: true, can_cancel: true }
    const { hook, props, queryClient } = setup(vi.fn(async () => ({ items: [item], live: true })))
    let finish!: () => void
    const cancelRun = vi.fn<ReturnType<typeof chatApi>['cancelRun']>(async (runId) => {
      await new Promise<void>((resolve) => {
        finish = resolve
      })
      return {
        state: 'requested',
        run: {
          id: runId,
          status: 'running',
          confirmed: false,
          dispatched: true,
          completion_verified: false,
        },
        payments: {
          amounts_visible: false,
          paid: { count: 0 },
          refused: 0,
          remaining_exposure: { count: 0 },
          reserved: { count: 0 },
        },
      }
    })
    hook.rerender({ ...props, client: { ...props.client, cancelRun }, detailRun: item })
    await flush()
    expect(hook.result.current.detail).not.toBeNull()
    act(() => hook.result.current.detail!.handlers.onStop(item))
    expect(cancelRun).toHaveBeenCalledWith('run_1')
    expect(hook.result.current.detail!.card.stopping).toBe(true)
    expect(hook.result.current.views[0]!.card.stopping).toBe(true)
    act(() => hook.result.current.views[0]!.handlers.onStop(item))
    expect(cancelRun).toHaveBeenCalledTimes(1)
    await act(async () => finish())
    await flush()
    expect(hook.result.current.detail!.card.stopping).toBe(true)
    act(() =>
      queryClient.setQueryData(['chat', 'agent-runs', 'agent-1', 'chat-1'], {
        items: [],
        live: true,
      }),
    )
    await flush()
    expect(hook.result.current.views).toEqual([])
    expect(hook.result.current.detail!.card.stopping).toBe(true)
    hook.rerender({
      ...props,
      client: { ...props.client, cancelRun },
      detailRun: { ...item, live: false },
    })
    await flush()
    expect(hook.result.current.detail!.card.stopping).toBe(false)
    hook.unmount()
    queryClient.clear()
  })

  it.each([
    { code: 'run_already_finished', status: 409, kind: 'info', text: 'It already finished.' },
    {
      code: 'feature_disabled',
      status: 403,
      kind: 'error',
      text: 'Stopping runs is turned off on this instance. Ask an admin to stop it.',
    },
    {
      code: 'not_found',
      status: 404,
      kind: 'error',
      text: "Could not stop the run. It is gone, or it isn't yours to stop.",
    },
  ] as const)(
    'explains a detail-only Stop refusal: $code',
    async ({ code, status, kind, text }) => {
      const item = { ...run('hidden-run'), status: 'running', live: true, can_cancel: true }
      const { hook, props, queryClient } = setup(vi.fn(async () => ({ items: [], live: true })))
      const cancelRun = vi.fn(async () => {
        throw new ApiError(code, status, [], { detail: { code } })
      })
      const notice = vi.spyOn(toast, kind)
      hook.rerender({ ...props, client: { ...props.client, cancelRun }, detailRun: item })
      await flush()
      expect(hook.result.current.views).toEqual([])
      act(() => hook.result.current.detail!.handlers.onStop(item))
      await flush()
      expect(cancelRun).toHaveBeenCalledWith('hidden-run')
      expect(hook.result.current.detail!.card.stopping).toBe(false)
      expect(notice).toHaveBeenCalledWith(text)
      hook.unmount()
      queryClient.clear()
    },
  )

  it('reconciles foreground idle polling and replaces a projected result only when its canonical message is loaded', async () => {
    const { hook, props, agentRuns, queryClient } = setup()
    await flush()
    expect(hook.result.current.views.map((view) => view.entry.runIds)).toEqual([['run_1']])
    expect(props.reconcile).not.toHaveBeenCalled()
    hook.rerender({
      ...props,
      turnInFlight: false,
      transcript: [
        {
          kind: 'message',
          message: {
            id: 'pending',
            role: 'user',
            status: 'sending',
            parts: [{ type: 'text', text: 'Question' }],
          },
        },
      ],
    })
    await flush()
    expect(props.reconcile).not.toHaveBeenCalled()
    hook.rerender({ ...props, turnInFlight: false })
    await flush()
    expect(props.reconcile).toHaveBeenCalledWith('chat-1')
    props.reconcile.mockClear()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RUN_POLL_MS)
    })
    await flush()
    expect(agentRuns).toHaveBeenCalledTimes(2)
    expect(props.reconcile).toHaveBeenCalledTimes(1)
    const message = historyToMessage({
      id: 'posted-result',
      role: 'assistant',
      client_msg_id: 'agent_post:run:run_1:schedule-result-v1',
      parts: [{ type: 'text', text: '400 USD', scheduled_run_result: { v: 1, run_id: 'run_1' } }],
    })
    if (!message) throw new Error('missing result message')
    hook.rerender({ ...props, turnInFlight: false, transcript: [{ kind: 'message', message }] })
    expect(hook.result.current.views).toEqual([])
    props.reconcile.mockClear()
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    act(() => focusManager.setFocused(false))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RUN_POLL_MS * 2)
    })
    expect(props.reconcile).not.toHaveBeenCalled()
    hook.unmount()
    queryClient.clear()
  })

  it('loads canonical background posts during an active answer when the rollout is enabled', async () => {
    const { hook, props, queryClient } = setup()
    hook.rerender({ ...props, backgroundRuns: true } as typeof props)
    await flush()
    expect(props.reconcile).toHaveBeenCalledWith('chat-1')
    expect(hook.result.current.views.map((view) => view.entry.runIds)).toEqual([['run_1']])
    hook.unmount()
    queryClient.clear()
  })

  it('ignores a previous conversation response and waits for the current active answer before reconciling', async () => {
    const pending = new Map<string | null, (value: { items: RunRow[]; live: boolean }) => void>()
    const agentRuns = vi.fn(
      (_agent: string, session: string | null) =>
        new Promise<{ items: RunRow[]; live: boolean }>((resolve) => pending.set(session, resolve)),
    )
    const { hook, props, queryClient } = setup(agentRuns)
    hook.rerender({ ...props, sessionId: 'chat-2', turnInFlight: false })
    await act(async () => {
      pending.get('chat-1')?.({ items: [run('run_1')], live: true })
    })
    await flush()
    expect(hook.result.current.views).toEqual([])
    expect(props.reconcile).not.toHaveBeenCalled()
    hook.rerender({ ...props, sessionId: 'chat-2', turnInFlight: true })
    await act(async () => {
      pending.get('chat-2')?.({ items: [run('run_2')], live: true })
    })
    await flush()
    expect(hook.result.current.views.map((view) => view.entry.runIds)).toEqual([['run_2']])
    expect(props.reconcile).not.toHaveBeenCalled()
    hook.rerender({
      ...props,
      sessionId: 'chat-2',
      turnInFlight: false,
      transcript: [
        {
          kind: 'message',
          message: {
            id: 'streamed-answer',
            role: 'assistant',
            streaming: true,
            parts: [{ type: 'text', text: 'Still writing' }],
          },
        },
      ],
    })
    await flush()
    expect(props.reconcile).not.toHaveBeenCalled()
    hook.rerender({ ...props, sessionId: 'chat-2', turnInFlight: false })
    await flush()
    expect(props.reconcile.mock.calls).toEqual([['chat-2']])
    hook.unmount()
    queryClient.clear()
  })

  it.each([true, false])(
    'shows a loaded run result without reporting it missing (canonical=%s)',
    async (canonical) => {
      vi.stubGlobal(
        'matchMedia',
        vi.fn(() => ({ matches: false })),
      )
      const { hook, props, queryClient } = setup()
      const runConversation = vi.fn(async () => ({ live: true, session_id: 'chat-1' }))
      const message = historyToMessage({
        id: 'posted-result',
        role: 'assistant',
        client_msg_id: 'agent_post:run:run_1:schedule-result-v1',
        parts: [{ type: 'text', text: '400 USD', scheduled_run_result: { v: 1, run_id: 'run_1' } }],
      })
      if (!message) throw new Error('missing result message')
      hook.rerender({
        ...props,
        client: { ...props.client, runConversation },
        transcript: canonical ? [{ kind: 'message', message }] : [],
      })
      const fixture = render(<div data-run-ids="run_1" />)
      const target = fixture.container.firstElementChild as HTMLElement
      const scroll = vi.fn()
      target.scrollIntoView = scroll
      await flush()
      expect(hook.result.current.views).toHaveLength(canonical ? 0 : 1)
      act(() => hook.result.current.showRun('run_1'))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(RUN_PENDING_GIVE_UP_MS + 1)
      })
      expect(scroll).toHaveBeenCalledTimes(1)
      expect(props.onMissing).not.toHaveBeenCalled()
      expect(props.onOpenConversation).not.toHaveBeenCalled()
      expect(runConversation).not.toHaveBeenCalled()
      hook.unmount()
      queryClient.clear()
    },
  )
})
