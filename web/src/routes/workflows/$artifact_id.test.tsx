import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import {
  CONSENT,
  LENDER_ID,
  READINESS_RED,
  SHOW,
  WF_ID,
} from '../../features/workflows/testing/fixtures'
import {
  bodyOf,
  json,
  OWNER,
  renderAt,
  requestsTo,
  stubFetch,
} from '../../features/workflows/testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({
  FlowDiagram: ({
    nodes,
    onOpen,
  }: {
    nodes: { id: string; title: string; openable?: boolean }[]
    onOpen: (id: string) => void
  }) => (
    <ul data-testid="diagram">
      {nodes.map((node) => (
        <li key={node.id}>
          {node.openable ? (
            <button type="button" onClick={() => onOpen(node.id)}>
              {`Diagram step ${node.title}`}
            </button>
          ) : (
            node.title
          )}
        </li>
      ))}
    </ul>
  ),
}))

stubFetch()

const PAGE = `/workflows/${WF_ID}`
const FORBIDDEN = () => json({ detail: { error: 'insufficient_level', message: 'no' } }, 403)

describe('Workflow detail', () => {
  it('hands the saved definition to the diagram and lists every step', async () => {
    renderAt(PAGE)
    expect(await screen.findByRole('heading', { name: 'Support watch' })).toBeInTheDocument()
    const source = (await screen.findByTestId('diagram')).textContent ?? ''
    for (const step of ['Read', 'Decide?', 'Ask', 'Notify']) expect(source).toContain(step)
    for (const path of ['Read', 'Decide', 'Decide › Ask', 'Notify'])
      expect(screen.getAllByText(path).length).toBeGreaterThan(0)
  })

  it('takes a step picked in the diagram to its description below', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    vi.stubGlobal(
      'matchMedia',
      vi
        .fn()
        .mockReturnValue({
          matches: false,
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
        }),
    )
    renderAt(PAGE)
    fireEvent.click(await screen.findByRole('button', { name: 'Diagram step Ask' }))
    const row = document.getElementById('workflow-step-Decide_20_E2_80_BA_20Ask')!
    expect(row).toHaveFocus()
    expect(scrolled).toHaveBeenCalled()
    vi.unstubAllGlobals()
  })

  it('checks the shown version, and asks the connections only on request', async () => {
    renderAt(`${PAGE}?tab=readiness`)
    expect(
      await screen.findByText(/has to acknowledge that Support Desk comments/),
    ).toBeInTheDocument()
    const asked = () =>
      requestsTo('GET', `/api/workflows/${WF_ID}/readiness`).map((r) => new URL(r.url))
    expect(asked().every((url) => url.searchParams.get('probe') === 'false')).toBe(true)
    expect(asked().every((url) => url.searchParams.get('version') === '2')).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Check connections' }))
    expect(await screen.findByText('Slack did not answer')).toBeInTheDocument()
    expect(asked().some((url) => url.searchParams.get('probe') === 'true')).toBe(true)
  })

  it('activates the latest version only after every disclosure is acknowledged', async () => {
    renderAt(PAGE, {
      [`POST /api/workflows/${WF_ID}/activation`]: () =>
        json({
          id: 'a-1',
          artifact_id: WF_ID,
          version_number: 2,
          definition_digest: 'sha256:2',
          owner_user_id: OWNER.id,
          activated_by: OWNER.id,
          authority_epoch: 2,
          state: 'active',
          acknowledgements: [],
          activated_at: '2026-10-27T10:00:00Z',
        }),
    })
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    fireEvent.click(activateButton)
    const dialog = await screen.findByRole('dialog')
    const confirm = within(dialog).getByRole('button', { name: 'Activate version 2' })
    await within(dialog).findByText('Support Desk comments reach #support-alerts')
    expect(confirm).toBeDisabled()
    fireEvent.click(within(dialog).getByRole('checkbox'))
    await waitFor(() => expect(confirm).toBeEnabled())
    const asked = requestsTo('GET', `/api/workflows/${WF_ID}/readiness`).map((r) => new URL(r.url))
    expect(asked.some((url) => url.searchParams.get('version') === '2')).toBe(true)
    fireEvent.click(confirm)
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/activation`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/activation`)).toEqual({
      version: 2,
      acknowledged: ['pair-1'],
    })
  })

  it('disables activation with the reason while a check is red', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}/readiness`]: () =>
        json({
          ...READINESS_RED,
          checks: [
            {
              code: 'connection_missing',
              status: 'red',
              kind: 'local',
              message: 'no connection named slack is set up',
              path: '',
              subject: 'slack',
            },
          ],
        }),
    })
    const button = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(button).toBeDisabled())
    expect(await screen.findByText(/no connection named slack is set up/)).toBeInTheDocument()
  })

  it('gives a reader no controls and says why readiness is hidden', async () => {
    renderAt(
      `${PAGE}?tab=readiness`,
      {
        [`GET /api/workflows/${WF_ID}/readiness`]: FORBIDDEN,
        [`GET /api/workflows/${WF_ID}/deputies`]: FORBIDDEN,
        [`GET /api/workflows/${WF_ID}/consents`]: FORBIDDEN,
      },
      { id: 'u-reader', email: 'reader@example.com' },
    )
    expect(await screen.findByText(/Only the owner and the owner’s deputies/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Activate version/ })).toBeNull()
  })

  it('lets the person a workflow asks lend their connection and then withdraw it', async () => {
    let lent = false
    const own = { ...CONSENT, person_user_id: LENDER_ID, connection_ref: 'slack' }
    renderAt(
      `${PAGE}?tab=settings`,
      {
        [`GET /api/workflows/${WF_ID}/deputies`]: FORBIDDEN,
        [`GET /api/workflows/${WF_ID}/consents`]: () => json({ data: lent ? [own] : [] }),
        [`POST /api/workflows/${WF_ID}/consents`]: () => {
          lent = true
          return json(own, 201)
        },
        [`DELETE /api/workflows/${WF_ID}/consents/${own.id}`]: () => {
          lent = false
          return new Response(null, { status: 204 })
        },
      },
      { id: LENDER_ID, email: 'lender@example.com' },
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Lend it…' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Lend connection' }))
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/consents`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/consents`)).toEqual({
      connection: 'Slack',
      operations: ['slack.post_message'],
      succession_allowed: false,
    })
    expect(
      await screen.findByRole('button', { name: /Withdraw the consent of You/ }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Lend it…' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /Withdraw the consent of You/ }))
    const confirm = await screen.findByRole('dialog')
    fireEvent.click(within(confirm).getByRole('button', { name: 'Withdraw' }))
    expect(await screen.findByRole('button', { name: 'Lend it…' })).toBeInTheDocument()
  })

  it('offers activation again when the authority changed under the active version', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}`]: () =>
        json({
          ...SHOW,
          active_version: 2,
          active_authority_epoch: 1,
          authority_epoch: 2,
          needs_reactivation: true,
        }),
    })
    expect(
      await screen.findByRole('button', { name: 'Activate version 2 again' }),
    ).toBeInTheDocument()
  })

  it('shows a deputy only the status, the reduced readiness and the pause controls', async () => {
    renderAt(
      PAGE,
      {
        [`GET /api/workflows/${WF_ID}`]: () =>
          json({
            ...SHOW,
            deputy_view: true,
            versions: [],
            version: null,
            paused: { at: '2026-10-20T09:00:00Z', reason: 'owner_request' },
          }),
        [`GET /api/workflows/${WF_ID}/readiness`]: () =>
          json({
            artifact_id: WF_ID,
            version_number: 1,
            digest: null,
            ready: false,
            authority_epoch: 1,
            checks: [
              {
                code: 'agent_missing',
                status: 'red',
                kind: 'local',
                message: '',
                path: '',
                subject: null,
              },
            ],
            disclosure: { acknowledgements_required: [], blocked: [] },
            duration_ms: 3,
            probed_connections: 0,
          }),
        [`GET /api/workflows/${WF_ID}/deputies`]: () => json({ detail: 'x' }, 404),
        [`POST /api/workflows/${WF_ID}/resume`]: () =>
          json({ paused: false, changed: true, by: 'deputy' }),
      },
      { id: 'u-dep', email: 'dana@example.com' },
    )
    expect(await screen.findByText('Agent missing')).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Definition' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Check connections' })).toBeNull()
    expect(screen.queryByRole('button', { name: /Activate version/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }))
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/resume`)).toHaveLength(1),
    )
  })
})
