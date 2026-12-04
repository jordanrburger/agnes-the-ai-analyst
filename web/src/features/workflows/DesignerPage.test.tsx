import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  WORKFLOW_ASK_MESSAGE as WORKFLOW_ASK,
  WORKFLOW_FRAME_READY_MESSAGE,
  WORKFLOW_CONVERSATION_MESSAGE,
  WORKFLOW_PROPOSED_MESSAGE,
  WORKFLOW_START_OVER_MESSAGE,
  WORKFLOW_WORKING_COPY_MESSAGE,
} from '../chat/workflowPropose'
import {
  handFirstAsk,
  stepAsk,
  WORKFLOW_SAVED_MESSAGE,
  WORKFLOW_TURN_END_MESSAGE,
} from './designer'
import userEvent from '@testing-library/user-event'
import { DOCK_STORAGE_KEY } from './designerDock'
import { DEFINITION_V2, SHOW, WF_ID } from './testing/fixtures'
import { bodyOf, json, renderAt, requestsTo, stubFetch, type Handler } from './testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({ FlowDiagram: () => null }))

stubFetch()

afterEach(() => vi.restoreAllMocks())

const PAGE = `/workflows/${WF_ID}`
const PREVIEW = `/api/workflows/${WF_ID}/edits/preview`

const EDITING: Record<string, Handler> = {
  'GET /api/workflows/dsl': () => json({ contracts: [], editor: undefined }),
  [`POST ${PREVIEW}`]: async (req) => {
    const body = (await req.json()) as { base_version: number; ops: unknown[] }
    return json({
      base_version: body.base_version,
      head_version: 2,
      definition: DEFINITION_V2,
      valid: true,
      errors: [],
      warnings: [],
      yaml: `workflow: support-watch\n# ${body.ops.length} ops\n`,
      changes: { steps: [], other: body.ops.length > 0 ? ['goal'] : [] },
      ops: body.ops.map((_, index) => ({ index, applied: true })),
      scope: {},
    })
  },
}

function post(
  frame: HTMLIFrameElement,
  data: unknown,
  init: { origin?: string; source?: Window | null } = {},
) {
  window.dispatchEvent(
    new MessageEvent('message', {
      data,
      origin: init.origin ?? window.location.origin,
      source: init.source === undefined ? frame.contentWindow : init.source,
    }),
  )
}

const designer = () => screen.queryByRole('dialog', { name: 'Designer' })
const bubble = () =>
  screen.queryByRole('button', { name: 'Continue: this conversation' }) ??
  screen.queryByRole('button', { name: /^Ask the designer/ })

async function openFrame(
  path = `${PAGE}?tab=diagram&designer=1`,
  overrides: Record<string, Handler> = {},
) {
  const view = renderAt(path, { ...EDITING, ...overrides })
  const region = await screen.findByRole('dialog', { name: 'Designer' })
  const frame = region.querySelector('iframe')!
  return { view, region, frame }
}

async function previewOps(): Promise<unknown[][]> {
  return Promise.all(
    requestsTo('POST', PREVIEW).map(
      async (req) => ((await req.clone().json()) as { ops: unknown[] }).ops,
    ),
  )
}

const goal = (value: string) => ({ op: 'set', step: null, field: 'goal', value })
const proposal = (ops: unknown[], baseVersion = 2) => ({
  type: WORKFLOW_PROPOSED_MESSAGE,
  artifactId: WF_ID,
  ops,
  baseVersion,
})

describe('Designer entry', () => {
  it('is offered to an editor in the header menu and as a bubble on the diagram', async () => {
    renderAt(`${PAGE}?tab=diagram`, EDITING)
    const trigger = await screen.findByRole('button', { name: 'More actions for Support watch' })
    trigger.focus()
    fireEvent.keyDown(trigger, { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Ask the designer' }))
    expect(await screen.findByRole('dialog', { name: 'Designer' })).toBeTruthy()
    expect(bubble()).toBeNull()
  })

  it.each([
    ['a reader', { can_manage: false }],
    ['a deputy', { deputy_view: true, can_manage: false, version: null, versions: [] }],
    ['a trashed workflow', { artifact_status: 'trashed' }],
    ['a service workflow for someone who is not an admin', { instance: true }],
  ])('is hidden for %s, even through a forged address', async (_name, patch) => {
    const view = renderAt(`${PAGE}?tab=diagram&designer=1&ask=notify`, {
      [`GET /api/workflows/${WF_ID}`]: () => json({ ...SHOW, ...patch }),
    })
    await screen.findAllByText(/Support watch|Readiness/)
    await waitFor(() => expect(view.router.state.location.searchStr).not.toContain('designer'))
    expect(bubble()).toBeNull()
    expect(designer()).toBeNull()
    expect(document.querySelector('iframe')).toBeNull()
  })

  it('opens the Diagram tab with the designer open from its address, and hides it keeping the conversation', async () => {
    const { view, region } = await openFrame(`${PAGE}?tab=runs&designer=1`)
    expect(view.router.state.location.searchStr).toBe('')
    expect(region.querySelector('iframe')?.getAttribute('src')).toBe(
      `/chat?embedded=1&workflow=${WF_ID}&propose=1`,
    )
    expect(within(region).queryByRole('button', { name: /Close|Minimize/ })).toBeNull()
    fireEvent.keyDown(within(region).getByRole('button', { name: 'Hide' }), { key: 'Escape' })
    expect(designer()).toBeNull()
    expect(document.querySelector('iframe')).not.toBeNull()
    expect(bubble()).toHaveAccessibleName('Continue: this conversation')
    fireEvent.click(bubble()!)
    const frame = document.querySelector('iframe')
    fireEvent.click(screen.getByRole('button', { name: 'Hide' }))
    expect(document.querySelector('iframe')).toBe(frame)
    expect(bubble()).not.toBeNull()
  })

  it('pins the designer to the window bottom, keeps that room free on the page and moves in the same frame', async () => {
    window.localStorage.removeItem(DOCK_STORAGE_KEY)
    const { region, frame } = await openFrame()
    const seam = () => screen.queryByRole('separator', { name: 'Resize the designer' })
    const pinned = region.parentElement!
    const room = () => document.querySelector<HTMLElement>('[aria-hidden="true"].tw\\:shrink-0')
    const before = Number(seam()!.getAttribute('aria-valuenow'))
    expect(pinned.className).toContain('tw:fixed')
    expect(pinned.style.bottom).toBe('0px')
    expect(pinned.style.height).toBe(`${before}px`)
    expect(room()!.style.height).toBe(`${before}px`)
    fireEvent.keyDown(seam()!, { key: 'ArrowUp' })
    expect(Number(seam()!.getAttribute('aria-valuenow'))).toBe(before + 16)
    expect(pinned.style.height).toBe(`${before + 16}px`)
    expect(room()!.style.height).toBe(`${before + 16}px`)
    expect(JSON.parse(window.localStorage.getItem(DOCK_STORAGE_KEY)!)).toMatchObject({
      height: before + 16,
    })
    const place = async (name: RegExp) => {
      await userEvent.click(within(region).getByRole('button', { name: 'Conversation options' }))
      await userEvent.click(await screen.findByRole('menuitem', { name }))
    }
    await place(/Pop out as a window/)
    expect(seam()).toBeNull()
    expect(pinned.style.height).toBe('')
    expect(region.className).toContain('tw:fixed')
    expect(document.querySelector('iframe')).toBe(frame)
    await place(/Move to bottom/)
    expect(seam()).not.toBeNull()
    expect(document.querySelector('iframe')).toBe(frame)
    window.localStorage.removeItem(DOCK_STORAGE_KEY)
  })
})

describe('Designer conversations', () => {
  const FRAME = `/chat?embedded=1&workflow=${WF_ID}&propose=1`
  const src = (region: HTMLElement) => region.querySelector('iframe')?.getAttribute('src')
  const tell = (region: HTMLElement, startOver: string) =>
    post(region.querySelector('iframe')!, {
      type: WORKFLOW_CONVERSATION_MESSAGE,
      artifactId: WF_ID,
      startOver,
    })
  const startOver = (region: HTMLElement) =>
    within(region).getByRole('button', { name: 'Start over' })

  it('starts over in the same conversation once there is something to forget', async () => {
    const { region } = await openFrame()
    expect(within(region).queryByRole('button', { name: /earlier conversation/ })).toBeNull()
    expect(startOver(region)).toHaveAttribute('aria-disabled', 'true')
    tell(region, 'busy')
    expect(startOver(region)).toHaveAttribute('aria-disabled', 'true')
    tell(region, 'ready')
    await waitFor(() => expect(startOver(region)).not.toHaveAttribute('aria-disabled', 'true'))
    const frame = region.querySelector('iframe')!
    const told = vi.spyOn(frame.contentWindow!, 'postMessage')
    fireEvent.click(startOver(region))
    expect(told).toHaveBeenCalledWith(
      { type: WORKFLOW_START_OVER_MESSAGE, artifactId: WF_ID },
      window.location.origin,
    )
    expect(region.querySelector('iframe')).toBe(frame)
    expect(src(region)).toBe(FRAME)
  })

  it('hands the first message of a new workflow to its frame, never in the address', async () => {
    handFirstAsk(WF_ID, 'Every Monday, tell finance')
    renderAt(`${PAGE}?tab=diagram`, EDITING)
    const region = await screen.findByRole('dialog', { name: 'Designer' })
    expect(src(region)).toBe(FRAME)
    const frame = region.querySelector('iframe')!
    const told = vi.spyOn(frame.contentWindow!, 'postMessage')
    const firstAsks = () =>
      told.mock.calls.filter(([data]) => (data as { type?: string }).type === WORKFLOW_ASK)
    post(frame, { type: WORKFLOW_FRAME_READY_MESSAGE, artifactId: WF_ID })
    post(frame, { type: WORKFLOW_FRAME_READY_MESSAGE, artifactId: WF_ID })
    expect(firstAsks()).toEqual([
      [
        {
          type: WORKFLOW_ASK,
          artifactId: WF_ID,
          id: 'send-1',
          text: 'Every Monday, tell finance',
          send: true,
        },
        window.location.origin,
      ],
    ])
  })
})

describe('Ask the designer', () => {
  const composerText = (frame: HTMLIFrameElement) =>
    new URL(frame.getAttribute('src') ?? '', window.location.origin).searchParams.get('q')

  it('names the step by its title and its name', () => {
    expect(stepAsk('notify_finance', 'Notify finance')).toBe(
      'Change the step “Notify finance” (`notify_finance`): ',
    )
  })

  it('opens the designer with the message in the chat composer and drops it from the address', async () => {
    window.sessionStorage.clear()
    const { view, frame } = await openFrame(`${PAGE}?tab=diagram&designer=1&ask=notify`)
    expect(composerText(frame)).toBe('Change the step “Notify” (`notify`): ')
    expect(view.router.state.location.searchStr).not.toContain('ask')
  })

  it('hands a later ask to the open frame instead of reloading it', async () => {
    const { view, frame } = await openFrame()
    const told = vi.spyOn(frame.contentWindow!, 'postMessage')
    post(frame, { type: WORKFLOW_FRAME_READY_MESSAGE, artifactId: WF_ID })
    await act(() => view.router.navigate({ href: `${PAGE}?tab=diagram&designer=1&ask=notify` }))
    await waitFor(() =>
      expect(told).toHaveBeenCalledWith(
        {
          type: WORKFLOW_ASK,
          artifactId: WF_ID,
          id: 'ask-1',
          text: 'Change the step “Notify” (`notify`): ',
          send: false,
        },
        window.location.origin,
      ),
    )
    expect(screen.getByRole('dialog', { name: 'Designer' }).querySelector('iframe')).toBe(frame)
    expect(composerText(frame)).toBeNull()
  })

  it('hands an ask to a designer reopened after it was hidden, in the same frame', async () => {
    const first = await openFrame()
    const firstTold = vi.spyOn(first.frame.contentWindow!, 'postMessage')
    post(first.frame, { type: WORKFLOW_FRAME_READY_MESSAGE, artifactId: WF_ID })
    await act(() =>
      first.view.router.navigate({ href: `${PAGE}?tab=diagram&designer=1&ask=notify` }),
    )
    await waitFor(() => expect(firstTold).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('button', { name: 'Hide' }))
    fireEvent.click(bubble()!)
    const frame = screen.getByRole('dialog', { name: 'Designer' }).querySelector('iframe')!
    expect(frame).toBe(first.frame)
    await act(() =>
      first.view.router.navigate({ href: `${PAGE}?tab=diagram&designer=1&ask=notify` }),
    )
    await waitFor(() =>
      expect(firstTold).toHaveBeenCalledWith(
        expect.objectContaining({ type: WORKFLOW_ASK, id: 'ask-2' }),
        window.location.origin,
      ),
    )
  })

  it('puts nothing in the composer for a link that names no step of the newest version', async () => {
    window.sessionStorage.clear()
    const { frame } = await openFrame(`${PAGE}?tab=diagram&designer=1&ask=nope`)
    expect(composerText(frame)).toBeNull()
  })
})

describe('Designer bridge', () => {
  it('sends the working copy when the frame is ready and again when it changes', async () => {
    const { frame } = await openFrame()
    const sent = vi.spyOn(frame.contentWindow!, 'postMessage')
    await waitFor(() => expect(requestsTo('POST', PREVIEW).length).toBeGreaterThan(0))
    await waitFor(() => {
      post(frame, { type: WORKFLOW_FRAME_READY_MESSAGE, artifactId: WF_ID })
      expect(sent).toHaveBeenCalledWith(
        {
          type: WORKFLOW_WORKING_COPY_MESSAGE,
          artifactId: WF_ID,
          baseVersion: 2,
          yaml: 'workflow: support-watch\n# 0 ops\n',
        },
        window.location.origin,
      )
    })
    post(frame, proposal([goal('G')]))
    await waitFor(() =>
      expect(sent).toHaveBeenLastCalledWith(
        expect.objectContaining({ yaml: 'workflow: support-watch\n# 1 ops\n' }),
        window.location.origin,
      ),
    )
  })

  it('applies a proposal as one undoable change, replaces it within a turn and stacks the next turn', async () => {
    const { frame } = await openFrame()
    await waitFor(() => expect(requestsTo('POST', PREVIEW).length).toBeGreaterThan(0))
    post(frame, proposal([goal('A'), { op: 'delete', step: 'notify' }]))
    expect(await screen.findByText('Changes to version 2')).toBeTruthy()
    await waitFor(async () =>
      expect((await previewOps()).at(-1)).toEqual([goal('A'), { op: 'delete', step: 'notify' }]),
    )
    post(frame, proposal([goal('B')]))
    await waitFor(async () => expect((await previewOps()).at(-1)).toEqual([goal('B')]))
    post(frame, { type: WORKFLOW_TURN_END_MESSAGE, artifactId: WF_ID })
    const next = [
      { op: 'delete', step: 'read' },
      { op: 'set', step: 'notify', field: 'title', value: 'Tell' },
    ]
    post(frame, proposal(next))
    await waitFor(async () => expect((await previewOps()).at(-1)).toEqual([goal('B'), ...next]))
    const told = await screen.findByText('The designer changed 2 steps.')
    fireEvent.click(within(told.closest('li')!).getByRole('button', { name: 'Undo' }))
    await waitFor(async () => expect((await previewOps()).at(-1)).toEqual([goal('B')]))
    const toasts = screen.getByRole('region', { name: /Notifications/ })
    const bar = (name: string) =>
      screen.getAllByRole('button', { name }).find((button) => !toasts.contains(button))!
    fireEvent.click(bar('Redo'))
    await waitFor(async () => expect((await previewOps()).at(-1)).toEqual([goal('B'), ...next]))
    fireEvent.click(bar('Undo'))
    await waitFor(async () => expect((await previewOps()).at(-1)).toEqual([goal('B')]))
  })

  it('lands a proposal made on Settings in the working copy of the newest version when another version is active', async () => {
    const view = renderAt(`${PAGE}?tab=settings`, EDITING)
    const trigger = await screen.findByRole('button', { name: 'More actions for Support watch' })
    trigger.focus()
    fireEvent.keyDown(trigger, { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Ask the designer' }))
    const region = await screen.findByRole('dialog', { name: 'Designer' })
    const frame = region.querySelector('iframe')!
    expect(view.router.state.location.searchStr).toContain('tab=settings')
    post(frame, { type: WORKFLOW_FRAME_READY_MESSAGE, artifactId: WF_ID })
    post(frame, proposal([goal('From settings')]))
    expect(await screen.findByText('Changes to version 2')).toBeTruthy()
    expect(view.router.state.location.searchStr).not.toContain('tab=settings')
    await waitFor(async () => expect((await previewOps()).at(-1)).toEqual([goal('From settings')]))
  })

  it('ignores proposals from another frame, origin, workflow or version', async () => {
    const { frame } = await openFrame()
    await waitFor(() => expect(requestsTo('POST', PREVIEW).length).toBeGreaterThan(0))
    post(frame, proposal([goal('X')]), { source: window })
    post(frame, proposal([goal('X')]), { origin: 'https://evil.example' })
    post(frame, { ...proposal([goal('X')]), artifactId: 'wf-other' })
    post(frame, proposal([goal('X')], 1))
    post(frame, proposal([{ op: 'drop_table', step: 'read' }]))
    post(frame, { ...proposal([goal('X')]), baseVersion: undefined })
    post(frame, proposal([goal('Y')]))
    await waitFor(async () => expect((await previewOps()).at(-1)).toEqual([goal('Y')]))
    expect((await previewOps()).flat()).not.toContainEqual(goal('X'))
  })
})

describe('Restore version K', () => {
  const RESTORE = `/api/workflows/${WF_ID}/versions/1/restore`
  const withTarget = () => json({ ...SHOW, undo_target: 1 })
  const designerSaved = (frame: HTMLIFrameElement) =>
    act(() => post(frame, { type: WORKFLOW_SAVED_MESSAGE, artifactId: WF_ID, version: 2 }))

  it('is offered only after the designer saved the head version', async () => {
    const { frame } = await openFrame(`${PAGE}?tab=diagram&designer=1`, {
      [`GET /api/workflows/${WF_ID}`]: withTarget,
    })
    await screen.findByRole('button', { name: 'Hide' })
    expect(screen.queryByRole('button', { name: /Restore version/ })).toBeNull()
    designerSaved(frame)
    expect(await screen.findByRole('button', { name: 'Restore version 1' })).toBeTruthy()
  })

  it('asks the server to go back from the head it saw, and says so when someone saved first', async () => {
    const { frame } = await openFrame(`${PAGE}?tab=diagram&designer=1`, {
      [`GET /api/workflows/${WF_ID}`]: withTarget,
      [`POST ${RESTORE}`]: () => json({ detail: { error: 'stale_revision' } }, 409),
    })
    designerSaved(frame)
    fireEvent.click(await screen.findByRole('button', { name: 'Restore version 1' }))
    expect(
      await screen.findByText('Someone saved a newer version; look at it before going back.'),
    ).toBeTruthy()
    expect(await bodyOf('POST', RESTORE)).toEqual({ base_version: 2 })
    await waitFor(() => expect(requestsTo('POST', RESTORE)).toHaveLength(1))
  })

  it('lists the problems of a version that no longer validates and saves nothing', async () => {
    const { frame } = await openFrame(`${PAGE}?tab=diagram&designer=1`, {
      [`GET /api/workflows/${WF_ID}`]: withTarget,
      [`POST ${RESTORE}`]: () =>
        json(
          {
            detail: {
              error: 'invalid_definition',
              message: 'the definition has 1 problem(s)',
              errors: [{ code: 'unknown_action', path: 'do.0', message: 'No such action' }],
              warnings: [],
            },
          },
          422,
        ),
    })
    designerSaved(frame)
    fireEvent.click(await screen.findByRole('button', { name: 'Restore version 1' }))
    expect(await screen.findByText(/do\.0: No such action/)).toBeTruthy()
  })

  it('is not offered when there is nothing to go back to', async () => {
    await openFrame()
    expect(screen.queryByRole('button', { name: /Restore version/ })).toBeNull()
  })
})
