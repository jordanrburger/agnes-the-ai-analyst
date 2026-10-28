import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState, type ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/errors'
import {
  BuilderShell,
  useBuilderConversation,
  type BuilderTurnReply,
  type BuilderTurnRequest,
} from './BuilderShell'

type Draft = { name: string }
type Send = (
  request: BuilderTurnRequest<Draft>,
  signal: AbortSignal,
) => Promise<BuilderTurnReply<Draft>>

function Page({ send, primaryAction }: { send: Send; primaryAction?: ReactNode }) {
  const [draft, setDraft] = useState<Draft>({ name: '' })
  const conversation = useBuilderConversation<Draft, Draft>({
    draft,
    send,
    onPatch: (patch) => setDraft((current) => ({ ...current, ...patch })),
  })
  return (
    <BuilderShell
      header={{ title: 'New model', primaryAction }}
      conversation={conversation}
      intro="Describe the model."
      configLabel="Draft"
      config={<output aria-label="draft name">{draft.name}</output>}
    />
  )
}

function renderShell(send: Send, primaryAction?: ReactNode) {
  const rootRoute = createRootRoute()
  const page = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    component: () => <Page send={send} primaryAction={primaryAction} />,
  })
  const router = createRouter({
    routeTree: rootRoute.addChildren([page]),
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(<RouterProvider router={router} />)
}

async function ask(text: string) {
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: text } })
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }))
}

describe('BuilderShell', () => {
  it('sends the draft and history, then merges the patch and shows the reply', async () => {
    const send = vi.fn<Send>().mockResolvedValue({
      reply: 'Named it **Orders**.',
      patch: { name: 'Orders' },
      suggestions: ['Add revenue'],
      engine: 'model',
      slots: [{ key: 'name', label: 'Name', known: true }],
    })
    renderShell(send)
    await ask('Call it Orders')
    expect(await screen.findByText('Orders', { selector: 'output' })).toBeInTheDocument()
    expect(send.mock.calls[0]?.[0]).toEqual({
      message: 'Call it Orders',
      history: [],
      draft: { name: '' },
    })
    expect(screen.getByRole('button', { name: 'Add revenue' })).toBeInTheDocument()
  })

  it('shows the hint from a refused turn and leaves the draft alone', async () => {
    const send = vi.fn<Send>().mockRejectedValue(
      new ApiError('Bad gateway', 502, undefined, {
        kind: 'builder_turn_failed',
        hint: 'The model timed out.',
      }),
    )
    renderShell(send)
    await ask('Call it Orders')
    expect(await screen.findByText('The model timed out.')).toBeInTheDocument()
    expect(screen.getByLabelText('draft name')).toBeEmptyDOMElement()
  })

  it('drops the answer of a stopped turn', async () => {
    let finish: (turn: BuilderTurnReply<Draft>) => void = () => {}
    const send = vi.fn<Send>(() => new Promise((resolve) => (finish = resolve)))
    renderShell(send)
    await ask('Call it Orders')
    fireEvent.click(await screen.findByRole('button', { name: 'Stop' }))
    finish({ reply: 'Late', patch: { name: 'Orders' }, suggestions: [], engine: 'model' })
    await waitFor(() => expect(send.mock.calls[0]?.[1].aborted).toBe(true))
    expect(screen.queryByText('Late')).not.toBeInTheDocument()
    expect(screen.getByLabelText('draft name')).toBeEmptyDOMElement()
  })
})

describe('BuilderShell width', () => {
  const send = vi.fn<Send>()
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  function measuredAt(width: number) {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        disconnect() {}
      },
    )
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
      width,
    } as DOMRect)
  }

  it('stacks the panes and keeps the header action when its own container is narrow', async () => {
    measuredAt(640)
    renderShell(send, <button type="button">Done</button>)
    expect(await screen.findByRole('button', { name: 'Done' })).toBeInTheDocument()
    expect(document.querySelector('.builder-shell__stack')).not.toBeNull()
    expect(document.querySelector('.builder-shell__panes')).toBeNull()
  })

  it('splits the panes when its container is wide', async () => {
    measuredAt(1100)
    renderShell(send, <button type="button">Done</button>)
    expect(await screen.findByRole('button', { name: 'Done' })).toBeInTheDocument()
    expect(document.querySelector('.builder-shell__panes')).not.toBeNull()
    expect(document.querySelector('.builder-shell__stack')).toBeNull()
  })
})
