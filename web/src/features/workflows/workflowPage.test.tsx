import { screen, waitFor, act, fireEvent, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { WF_ID, RUN_LIVE, RUN_LIVE_DETAIL } from './testing/fixtures'
import * as harness from './testing/harness'
import { json, renderAt, stubFetch } from './testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({
  FlowDiagram: () => <div data-testid="diagram" />,
}))

stubFetch()

const PAGE = `/workflows/${WF_ID}`

const SLOTS = /^(Run now|Stop run|Activate version)/

function order(): string[] {
  return screen
    .getAllByRole('button')
    .map((button) => button.textContent?.match(SLOTS)?.[1])
    .filter((name): name is string => name !== undefined)
}

describe('the bare workflow link while a run waits', () => {
  it('never draws Design before it opens Runs', async () => {
    const designSelected: boolean[] = []
    const watch = new MutationObserver(() => {
      const design = screen.queryByRole('tab', { name: 'Design' })
      designSelected.push(design?.getAttribute('aria-selected') === 'true')
    })
    watch.observe(document.body, { subtree: true, childList: true, attributes: true })
    const view = renderAt(`/workflows/${WF_ID}`)
    await waitFor(() => expect(view.router.state.location.search).toMatchObject({ tab: 'runs' }))
    watch.disconnect()
    expect(designSelected).not.toContain(true)
  })
})

describe('header', () => {
  it('keeps Activate primary and never swaps buttons while the shown run loads', async () => {
    let release: () => void = () => undefined
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    renderAt(`${PAGE}?tab=runs&run=run-live`, {
      [`GET /api/workflow-runs/${RUN_LIVE.id}`]: async () => {
        await gate
        return json(RUN_LIVE_DETAIL)
      },
    })
    const activate = await screen.findByRole('button', { name: /^Activate version/ })
    const before = activate.textContent
    expect(screen.getByRole('button', { name: 'Stop run' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    await act(async () => {
      release()
      await gate
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Stop run' })).not.toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    const after = screen.getByRole('button', { name: /^Activate version/ })
    expect(after.textContent).toBe(before)
    expect(screen.getByRole('button', { name: 'Run now' })).toBeInTheDocument()
  })
})

describe('header slots', () => {
  it('keeps Run now, Stop run and the primary in fixed places from loading to stopped', async () => {
    let release: () => void = () => undefined
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    let stopped = false
    renderAt(`${PAGE}?tab=runs&run=run-live`, {
      [`GET /api/workflow-runs/${RUN_LIVE.id}`]: async () => {
        await gate
        return json(
          stopped
            ? {
                ...RUN_LIVE_DETAIL,
                run: { ...RUN_LIVE, state: 'cancelled', finished_at: '2026-10-27T08:05:00Z' },
              }
            : RUN_LIVE_DETAIL,
        )
      },
      [`POST /api/workflow-runs/${RUN_LIVE.id}/cancel`]: () => {
        stopped = true
        return json({ run_id: RUN_LIVE.id, state: 'cancelled', already_finished: false })
      },
    })
    await screen.findByRole('button', { name: 'Run now' })
    const pending = order()
    expect(pending).toEqual(['Run now', 'Stop run', 'Activate version'])
    expect(screen.getByRole('button', { name: 'Stop run' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )

    await act(async () => {
      release()
      await gate
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Stop run' })).not.toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    expect(order()).toEqual(pending)

    fireEvent.click(screen.getByRole('button', { name: 'Stop run' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes, stop the run' }))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Stop run' })).toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    expect(order()).toEqual(pending)
  })

  it('reserves the slots on in-app navigation to a run', async () => {
    let release: () => void = () => undefined
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    renderAt(PAGE, {
      [`GET /api/workflow-runs/${RUN_LIVE.id}`]: async () => {
        await gate
        return json(RUN_LIVE_DETAIL)
      },
    })
    await screen.findByRole('button', { name: 'Run now' })
    const frames: string[] = []
    const watch = new MutationObserver(() => frames.push(order().join('|')))
    watch.observe(document.body, { childList: true, subtree: true, attributes: true })
    await act(async () => {
      await harness.latestRouter?.navigate({ href: `${PAGE}?tab=runs&run=run-live` })
    })
    await act(async () => {
      release()
      await gate
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Stop run' })).not.toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    watch.disconnect()
    const first = frames.findIndex((frame) => frame.includes('Stop run'))
    expect(first).toBeGreaterThanOrEqual(0)
    for (const frame of frames.slice(first)) expect(frame).toBe('Run now|Stop run|Activate version')
  })
})

describe('Cancel', () => {
  it('asks to discard only while something is still changed', async () => {
    const { cancelNeedsAsk } = await import('./editor/discardAsk')
    expect(cancelNeedsAsk(true, false)).toBe(true)
    expect(cancelNeedsAsk(true, true)).toBe(false)
    expect(cancelNeedsAsk(false, false)).toBe(false)
  })
})
