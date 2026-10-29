import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { APPROVAL_DETAIL } from './testing/fixtures'
import { json, renderAt, requestsTo, stubFetch } from './testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({ FlowDiagram: () => null }))

stubFetch()

const PAGE = '/workflow-approvals/ap-1'
const DETAIL = 'GET /api/workflow-approvals/ap-1'
const DECISION = 'POST /api/workflow-approvals/ap-1/decision'

describe('Workflow approval page', () => {
  it('shows the exact content under the workflow title and links to the workflow', async () => {
    renderAt(PAGE, { [DETAIL]: () => json(APPROVAL_DETAIL) })
    expect(await screen.findByText(/Two customers cannot log in/)).toBeInTheDocument()
    expect(screen.getByText('Support alerts')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open the workflow' })).toBeInTheDocument()
  })

  it('names the action in plain words and keeps the contract id as a secondary line', async () => {
    renderAt(PAGE, { [DETAIL]: () => json(APPROVAL_DETAIL) })
    expect(await screen.findByText('Post to Slack')).toBeInTheDocument()
    expect(screen.getByText('slack.post_message')).toBeInTheDocument()
  })

  it('says where each field of the action comes from, or that it could not be determined', async () => {
    renderAt(PAGE, { [DETAIL]: () => json(APPROVAL_DETAIL) })
    expect(await screen.findByRole('heading', { name: 'Where the values come from' })).toBeVisible()
    expect(await screen.findByText("from the workflow's channel setting")).toBeInTheDocument()
    expect(screen.getByText('written by the agent in step Assess')).toBeInTheDocument()
  })

  it('says the origins could not be determined when the server sent none for shown content', async () => {
    renderAt(PAGE, { [DETAIL]: () => json({ ...APPROVAL_DETAIL, origins: null }) })
    expect(
      await screen.findByText('Not available. Check what is sent above before approving.'),
    ).toBeInTheDocument()
  })

  it('offers no link to a workflow the reader cannot open', async () => {
    renderAt(PAGE, { [DETAIL]: () => json({ ...APPROVAL_DETAIL, workflow_url: null }) })
    expect(await screen.findByText(/Two customers cannot log in/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Open the workflow' })).toBeNull()
  })

  it('refetches after a refusal and drops the dialog and buttons once the approval is closed', async () => {
    let closed = false
    renderAt(PAGE, {
      [DETAIL]: () =>
        json(closed ? { ...APPROVAL_DETAIL, state: 'cancelled', content: null } : APPROVAL_DETAIL),
      [DECISION]: () => {
        closed = true
        return json({ detail: { error: 'approval_closed', message: 'no longer open' } }, 409)
      },
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve' }))
    expect(await screen.findByText('This approval was cancelled')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(requestsTo('GET', '/api/workflow-approvals/ap-1').length).toBeGreaterThan(1)
  })

  it('drops a dialog opened for one approval when another approval opens', async () => {
    const { router } = renderAt(PAGE, {
      [DETAIL]: () => json(APPROVAL_DETAIL),
      'GET /api/workflow-approvals/ap-2': () => json({ ...APPROVAL_DETAIL, id: 'ap-2' }),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    await router.navigate({
      to: '/workflow-approvals/$approval_id',
      params: { approval_id: 'ap-2' },
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(await screen.findByRole('button', { name: 'Approve' })).toBeInTheDocument()
  })

  it('says an expired approval expired and offers no decision', async () => {
    renderAt(PAGE, {
      [DETAIL]: () => json({ ...APPROVAL_DETAIL, state: 'expired', content: null }),
    })
    expect(await screen.findByText('This approval expired')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Reject' })).toBeNull()
  })

  it('does not claim an approved action was sent', async () => {
    renderAt(PAGE, {
      [DETAIL]: () => json({ ...APPROVAL_DETAIL, state: 'approved', content: null }),
    })
    expect(await screen.findByText('Approved')).toBeInTheDocument()
    expect(screen.queryByText(/\b(was|been|is) sent\b/i)).toBeNull()
  })

  it('shows the not-found state when the approval is not visible', async () => {
    renderAt(PAGE, {
      [DETAIL]: () => json({ detail: { error: 'not_found', message: 'no such approval' } }, 404),
    })
    expect(await screen.findByText(/does not exist or was not asked of you/)).toBeInTheDocument()
  })
})
