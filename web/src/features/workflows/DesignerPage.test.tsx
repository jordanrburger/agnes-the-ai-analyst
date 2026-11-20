import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DesignerChat } from './DesignerChat'
import { stepAsk, versionLine, WORKFLOW_SAVED_MESSAGE, WORKFLOW_TURN_END_MESSAGE } from './designer'
import { SHOW, WF_ID } from './testing/fixtures'
import {
  bodyOf,
  json,
  OWNER,
  renderAt,
  requestsTo,
  stubFetch,
  type Handler,
} from './testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({ FlowDiagram: () => null }))

stubFetch()

afterEach(() => vi.restoreAllMocks())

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

describe('Designer chat bridge', () => {
  it('only refetches, and only for its own frame, origin, shape and workflow', () => {
    const onChange = vi.fn()
    const view = render(<DesignerChat artifactId={WF_ID} onChange={onChange} />)
    const frame = view.container.querySelector('iframe')!
    expect(frame.getAttribute('src')).toBe(`/chat?embedded=1&workflow=${WF_ID}`)

    post(
      frame,
      { type: WORKFLOW_SAVED_MESSAGE, artifactId: WF_ID },
      { origin: 'https://evil.example' },
    )
    post(frame, { type: WORKFLOW_SAVED_MESSAGE, artifactId: WF_ID }, { source: window })
    post(frame, { type: WORKFLOW_SAVED_MESSAGE, artifactId: 'other-workflow' })
    post(frame, { type: 'agnes:something-else', artifactId: WF_ID })
    post(frame, 'workflow-saved')
    post(frame, null)
    expect(onChange).not.toHaveBeenCalled()

    post(frame, { type: WORKFLOW_SAVED_MESSAGE, artifactId: WF_ID, version: 99 })
    post(frame, { type: WORKFLOW_TURN_END_MESSAGE, artifactId: WF_ID })
    expect(onChange).toHaveBeenCalledTimes(2)
    expect(onChange).toHaveBeenNthCalledWith(1)
  })
})

describe('Designer entry', () => {
  const entry = () => screen.queryAllByRole('button', { name: /designer/i })

  it('is offered to an editor of a live workflow in the header menu, not on the diagram', async () => {
    renderAt(`/workflows/${WF_ID}`)
    const trigger = await screen.findByRole('button', { name: 'More actions for Support watch' })
    trigger.focus()
    fireEvent.keyDown(trigger, { key: 'Enter' })
    expect(await screen.findByRole('menuitem', { name: 'Edit with designer' })).toBeTruthy()
    expect(entry()).toHaveLength(0)
  })

  it.each([
    ['a reader', { can_manage: false }],
    ['a deputy', { deputy_view: true, can_manage: false, version: null, versions: [] }],
    ['a trashed workflow', { artifact_status: 'trashed' }],
  ])('is hidden for %s, even through a forged address', async (_name, patch) => {
    const view = renderAt(`/workflows/${WF_ID}?designer=1`, {
      [`GET /api/workflows/${WF_ID}`]: () => json({ ...SHOW, ...patch }),
    })
    await screen.findAllByText(/Support watch|Readiness/)
    expect(entry()).toHaveLength(0)
    await waitFor(() => expect(view.router.state.location.searchStr).not.toContain('designer'))
    expect(screen.queryByRole('region', { name: 'Designer chat' })).toBeNull()
  })

  it('opens the designer beside the diagram and says which version is drawn', async () => {
    renderAt(`/workflows/${WF_ID}?designer=1`)
    const chat = await screen.findByRole('region', { name: 'Designer chat' })
    expect(chat.querySelector('iframe')?.getAttribute('src')).toContain(`workflow=${WF_ID}`)
    expect(screen.getByText('Version 2, not active · version 1 is active')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Done' }))
  })
})

describe('Saved version bar', () => {
  const OTHER = { id: 'u-editor', email: 'editor@example.com' }

  async function openAndSave(
    data: Record<string, unknown>,
    viewer = OWNER,
    overrides: Record<string, Handler> = {},
  ) {
    renderAt(`/workflows/${WF_ID}?designer=1`, overrides, viewer)
    const chat = await screen.findByRole('region', { name: 'Designer chat' })
    const frame = chat.querySelector('iframe')!
    post(frame, { type: WORKFLOW_TURN_END_MESSAGE, artifactId: WF_ID })
    post(frame, data)
    return frame
  }

  const savedBar = async () =>
    waitFor(() => {
      const found = screen.getAllByRole('status').find((el) => /saved/i.test(el.textContent ?? ''))
      if (!found) throw new Error('no saved bar')
      return found
    })
  const link = (name: string) => screen.queryByRole('link', { name })

  it('shows nothing before a save event, including after a turn ends or a save without a version', async () => {
    await openAndSave({ type: WORKFLOW_SAVED_MESSAGE, artifactId: WF_ID })
    await screen.findByText('Version 2, not active · version 1 is active')
    expect(
      screen.queryAllByRole('status').filter((el) => /saved/i.test(el.textContent ?? '')),
    ).toHaveLength(0)
  })

  it('names the saved version and leaves the designer for its readiness and activation', async () => {
    await openAndSave({ type: WORKFLOW_SAVED_MESSAGE, artifactId: WF_ID, version: 2 })
    expect((await savedBar()).textContent).toContain('2')
    expect(link('Check readiness')?.getAttribute('href')).toBe(
      `/workflows/${WF_ID}?tab=readiness&version=2`,
    )
    expect(link('Review and activate')?.getAttribute('href')).toBe(`/workflows/${WF_ID}?activate=2`)
  })

  it('offers the newer head instead of the saved version', async () => {
    await openAndSave({ type: WORKFLOW_SAVED_MESSAGE, artifactId: WF_ID, version: 1 })
    await savedBar()
    expect(link('Review and activate')?.getAttribute('href')).toBe(`/workflows/${WF_ID}?activate=2`)
    expect(link('Check readiness')?.getAttribute('href')).toBe(
      `/workflows/${WF_ID}?tab=readiness&version=2`,
    )
  })

  it('offers no activation while the workflow is paused, but keeps the readiness check', async () => {
    await openAndSave({ type: WORKFLOW_SAVED_MESSAGE, artifactId: WF_ID, version: 2 }, OWNER, {
      [`GET /api/workflows/${WF_ID}`]: () => json({ ...SHOW, paused: { reason: 'owner_request' } }),
    })
    expect((await savedBar()).textContent).toMatch(/paused/i)
    expect(link('Review and activate')).toBeNull()
    expect(link('Check readiness')?.getAttribute('href')).toBe(
      `/workflows/${WF_ID}?tab=readiness&version=2`,
    )
  })

  it('tells a plain editor on a paused workflow to ask the owner to resume it, with no links', async () => {
    await openAndSave({ type: WORKFLOW_SAVED_MESSAGE, artifactId: WF_ID, version: 2 }, OTHER, {
      [`GET /api/workflows/${WF_ID}`]: () => json({ ...SHOW, paused: { reason: 'owner_request' } }),
    })
    await waitFor(async () => {
      const text = (await savedBar()).textContent ?? ''
      expect(text).toMatch(/paused/i)
      expect(text).toContain('Olga Owner')
      expect(text).toContain('2')
    })
    expect(link('Review and activate')).toBeNull()
    expect(link('Check readiness')).toBeNull()
  })

  it('sends a plain editor to the owner instead of offering links', async () => {
    await openAndSave({ type: WORKFLOW_SAVED_MESSAGE, artifactId: WF_ID, version: 2 }, OTHER)
    await waitFor(async () => expect((await savedBar()).textContent).toContain('Olga Owner'))
    expect(link('Review and activate')).toBeNull()
    expect(link('Check readiness')).toBeNull()
  })
})

describe('Ask the designer', () => {
  const composerText = (region: HTMLElement) => {
    const src = region.querySelector('iframe')?.getAttribute('src') ?? ''
    return new URL(src, window.location.origin).searchParams.get('q')
  }

  it('names the step by its title and its name', () => {
    expect(stepAsk('notify_finance', 'Notify finance')).toBe(
      'Change the step “Notify finance” (`notify_finance`): ',
    )
  })

  it('opens designer mode with the message in the chat composer and drops it from the address', async () => {
    const view = renderAt(`/workflows/${WF_ID}?designer=1&ask=notify`)
    const chat = await screen.findByRole('region', { name: 'Designer chat' })
    await waitFor(() => expect(composerText(chat)).toBe('Change the step “Notify” (`notify`): '))
    await waitFor(() => expect(view.router.state.location.searchStr).not.toContain('ask'))
    expect(composerText(chat)).toBe('Change the step “Notify” (`notify`): ')
  })

  it('puts nothing in the composer for a link that names no step of the newest version', async () => {
    const view = renderAt(`/workflows/${WF_ID}?designer=1&ask=nope`)
    const chat = await screen.findByRole('region', { name: 'Designer chat' })
    await waitFor(() => expect(view.router.state.location.searchStr).not.toContain('ask'))
    expect(composerText(chat)).toBeNull()
  })
})

describe('versionLine', () => {
  it('separates the drawn version from the active one', () => {
    expect(versionLine({ ...SHOW, active_version: 2 })).toBe('Version 2 · active')
    expect(versionLine({ ...SHOW, active_version: null })).toBe('Version 2, not active')
  })
})

describe('Restore version K', () => {
  const RESTORE = `/api/workflows/${WF_ID}/versions/1/restore`
  const withTarget = () => json({ ...SHOW, undo_target: 1 })

  it('asks the server to go back from the head it saw, and says so when someone saved first', async () => {
    renderAt(`/workflows/${WF_ID}?designer=1`, {
      [`GET /api/workflows/${WF_ID}`]: withTarget,
      [`POST ${RESTORE}`]: () => json({ detail: { error: 'stale_revision' } }, 409),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Restore version 1' }))
    expect(
      await screen.findByText('Someone saved a newer version; look at it before going back.'),
    ).toBeTruthy()
    expect(await bodyOf('POST', RESTORE)).toEqual({ base_version: 2 })
    await waitFor(() => expect(requestsTo('POST', RESTORE)).toHaveLength(1))
  })

  it('lists the problems of a version that no longer validates and saves nothing', async () => {
    renderAt(`/workflows/${WF_ID}?designer=1`, {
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
    fireEvent.click(await screen.findByRole('button', { name: 'Restore version 1' }))
    expect(await screen.findByText(/do\.0: No such action/)).toBeTruthy()
  })

  it('is not offered when there is nothing to go back to', async () => {
    renderAt(`/workflows/${WF_ID}?designer=1`)
    await screen.findByRole('region', { name: 'Designer chat' })
    expect(screen.queryByRole('button', { name: /Restore version/ })).toBeNull()
  })
})
