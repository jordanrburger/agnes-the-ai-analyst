import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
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
  stream: (text: string) => void,
) => Promise<BuilderTurnReply<Draft>>

function Page({ send }: { send: Send }) {
  const [draft, setDraft] = useState<Draft>({ name: '' })
  const conversation = useBuilderConversation<Draft, Draft>({
    draft,
    send,
    onPatch: (patch) => setDraft((current) => ({ ...current, ...patch })),
  })
  return (
    <BuilderShell
      header={{ title: 'New model' }}
      conversation={conversation}
      intro="Describe the model."
      configLabel="Draft"
      config={<output aria-label="draft name">{draft.name}</output>}
    />
  )
}

function renderShell(send: Send) {
  const rootRoute = createRootRoute()
  const page = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    component: () => <Page send={send} />,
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

  it('shows the reply as it streams, then the finished reply', async () => {
    let finish: (turn: BuilderTurnReply<Draft>) => void = () => {}
    let stream: (text: string) => void = () => {}
    const send = vi.fn<Send>((_request, _signal, onStream) => {
      stream = onStream
      return new Promise((resolve) => (finish = resolve))
    })
    renderShell(send)
    await ask('Call it Orders')
    await waitFor(() => expect(send).toHaveBeenCalled())
    stream('Naming it')
    expect(await screen.findByText('Naming it')).toBeInTheDocument()
    finish({
      reply: 'Named it Orders.',
      patch: { name: 'Orders' },
      suggestions: [],
      engine: 'model',
    })
    expect(await screen.findByText('Named it Orders.')).toBeInTheDocument()
    expect(screen.queryByText('Naming it')).not.toBeInTheDocument()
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

function dropOn(element: HTMLElement, file: File) {
  const dataTransfer = { files: [file], types: ['Files'] }
  fireEvent.dragEnter(element, { dataTransfer })
  fireEvent.drop(element, { dataTransfer })
}

function renderChatDrop(disabled: boolean, onFiles: (files: File[]) => void) {
  const rootRoute = createRootRoute()
  const page = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    component: () => (
      <BuilderShell
        header={{ title: 'Builder' }}
        configLabel="Draft"
        config={null}
        chatLabel="Builder conversation"
        chatDrop={{ onFiles, disabled }}
        chat={
          <>
            <p>Transcript</p>
            <form aria-label="Composer" onDrop={(event) => event.preventDefault()} />
          </>
        }
      />
    ),
  })
  const router = createRouter({
    routeTree: rootRoute.addChildren([page]),
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(<RouterProvider router={router} />)
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 20))

describe('BuilderShell chatDrop', () => {
  it('takes a file dropped anywhere on the conversation pane', async () => {
    const onFiles = vi.fn()
    renderChatDrop(false, onFiles)
    const file = new File(['# Runbook'], 'runbook.md', { type: 'text/markdown' })
    dropOn(await screen.findByText('Transcript'), file)
    await waitFor(() => expect(onFiles).toHaveBeenCalledWith([file]))
    expect(screen.getByRole('region', { name: 'Builder conversation' })).toBeInTheDocument()
  })

  it('leaves a drop the composer already took to the composer', async () => {
    const onFiles = vi.fn()
    renderChatDrop(false, onFiles)
    dropOn(await screen.findByRole('form', { name: 'Composer' }), new File(['x'], 'x.md'))
    await settle()
    expect(onFiles).not.toHaveBeenCalled()
  })

  it('takes nothing while the drop is off', async () => {
    const onFiles = vi.fn()
    renderChatDrop(true, onFiles)
    dropOn(await screen.findByText('Transcript'), new File(['x'], 'x.md'))
    await settle()
    expect(onFiles).not.toHaveBeenCalled()
  })
})

describe('BuilderShell settingsOnly', () => {
  it('shows the configuration alone, with no conversation or preview pane', async () => {
    const rootRoute = createRootRoute()
    const page = createRoute({
      getParentRoute: () => rootRoute,
      path: '/',
      component: () => (
        <BuilderShell
          header={{ title: 'Brain', subtitle: 'Advanced settings' }}
          settingsOnly
          configLabel="Advanced settings"
          configHint="changes save as you make them"
          config={<p>Triggers</p>}
        />
      ),
    })
    const router = createRouter({
      routeTree: rootRoute.addChildren([page]),
      history: createMemoryHistory({ initialEntries: ['/'] }),
    })
    render(<RouterProvider router={router} />)
    expect(await screen.findByText('Triggers')).toBeInTheDocument()
    expect(screen.getByText('changes save as you make them')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Conversation' })).toBeNull()
  })
})
