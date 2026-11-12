import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { APPROVAL, APPROVAL_UNVERIFIED, WF_ID } from './testing/fixtures'
import { bodyOf, json, renderAt, requestsTo, stubFetch } from './testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({ FlowDiagram: () => null }))

stubFetch()

const TAB = `/workflows/${WF_ID}?tab=approvals`
const DECISION = 'POST /api/workflow-approvals/ap-1/decision'

describe('Workflow approvals', () => {
  it('asks the server for this workflow’s approvals and shows the exact content', async () => {
    renderAt(TAB)
    expect(await screen.findByText(/Two customers cannot log in/)).toBeInTheDocument()
    expect(screen.getByText(/#support-alerts/)).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Approve' })).toHaveLength(1)
    const asked = requestsTo('GET', '/api/workflow-approvals').map((r) => new URL(r.url))
    expect(asked.every((url) => url.searchParams.get('artifact_id') === WF_ID)).toBe(true)
  })

  it('opens only the first of several approvals and names the step and action in words', async () => {
    const second = { ...APPROVAL, id: 'ap-2', step: 'second_note', contract: 'email.send' }
    renderAt(TAB, {
      'GET /api/workflow-approvals': () => json({ data: [APPROVAL, second] }),
    })
    expect(await screen.findByText('Notify · Post to Slack')).toBeInTheDocument()
    expect(screen.getByText('Second note · Send an email')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Approve' })).toHaveLength(1)
  })

  it('approves only after confirming, sending the hash of what was shown', async () => {
    renderAt(TAB, {
      [DECISION]: () =>
        json({ id: 'ap-1', state: 'approved', decided_via: 'person', decided_at: null }),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    const dialog = await screen.findByRole('dialog')
    expect(requestsTo('POST', '/api/workflow-approvals/ap-1/decision')).toHaveLength(0)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve' }))
    await waitFor(() =>
      expect(requestsTo('POST', '/api/workflow-approvals/ap-1/decision')).toHaveLength(1),
    )
    expect(await bodyOf('POST', '/api/workflow-approvals/ap-1/decision')).toEqual({
      decision: 'approve',
      payload_hash: APPROVAL.payload_hash,
    })
  })

  it('rejects an approval', async () => {
    renderAt(TAB, {
      [DECISION]: () =>
        json({ id: 'ap-1', state: 'denied', decided_via: 'person', decided_at: null }),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Reject' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Wrong channel' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Reject' }))
    await waitFor(() =>
      expect(requestsTo('POST', '/api/workflow-approvals/ap-1/decision')).toHaveLength(1),
    )
    expect(await bodyOf('POST', '/api/workflow-approvals/ap-1/decision')).toEqual({
      decision: 'reject',
      payload_hash: APPROVAL.payload_hash,
      reason: 'Wrong channel',
    })
  })

  it('shows the refusal in the dialog when the content changed', async () => {
    renderAt(TAB, {
      [DECISION]: () =>
        json({ detail: { error: 'payload_conflict', message: 'the content changed' } }, 409),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve' }))
    expect(await within(dialog).findByText('the content changed')).toBeInTheDocument()
  })

  it('offers no Approve for content that could not be verified', async () => {
    renderAt(TAB, {
      'GET /api/workflow-approvals': () => json({ data: [APPROVAL_UNVERIFIED] }),
    })
    expect(await screen.findByRole('button', { name: 'Reject' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeInTheDocument()
  })

  it('says when nothing waits', async () => {
    renderAt(TAB, { 'GET /api/workflow-approvals': () => json({ data: [] }) })
    await waitFor(() => expect(requestsTo('GET', '/api/workflow-approvals')).toHaveLength(1))
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Reject' })).toBeNull()
    expect(screen.queryByRole('list', { name: 'Approvals waiting' })).toBeNull()
  })
})
