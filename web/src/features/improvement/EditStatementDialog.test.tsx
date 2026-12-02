import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { EditStatementDialog } from './EditStatementDialog'
import type { ProposalSummary } from './types'

const proposal = (): ProposalSummary => ({
  id: 'prop_1',
  target_kind: 'memory',
  action: 'create',
  target_id: null,
  status: 'verified',
  subject: 'bench',
  title: 'Bench',
  statement: 'Bench is is_bench',
  scope: 'all',
  audience: 'all',
  domain_ids: ['md_finance'],
  conflict_item_ids: [],
  support_distinct_users: 2,
  evidence_count: 3,
  evidence_people: 2,
  single_person_org_wide: false,
  evidence_conversations: 3,
  signal_kinds: {},
  shared_with: { kind: 'everyone', groups: [], unshared_domains: [], narrowed_by: [] },
  directive_findings: [],
  policy_decision: null,
  decided_by: null,
  decided_at: null,
  decision_note: null,
  created_at: '2026-10-10T09:00:00Z',
  promoted_from_source_gap: false,
  can_decide: true,
  can_merge: false,
  content_hidden: false,
})

const subject = (props: Partial<Parameters<typeof EditStatementDialog>[0]> = {}) => {
  const onSave = vi.fn()
  const onCancel = vi.fn()
  render(
    <EditStatementDialog
      proposal={proposal()}
      busy={false}
      canDiscardOriginal
      onCancel={onCancel}
      onSave={onSave}
      {...props}
    />,
  )
  return {
    onSave,
    onCancel,
    dialog: within(screen.getByRole('dialog', { name: 'Edit the statement' })),
  }
}

describe('EditStatementDialog', () => {
  it('starts from the proposal and cannot save it unchanged', () => {
    const { dialog } = subject()
    expect(dialog.getByLabelText('Statement')).toHaveValue(proposal().statement)
    expect(dialog.getByRole('button', { name: 'Save and re-check' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('saves the new statement with the one it started from', async () => {
    const { dialog, onSave } = subject()
    const user = userEvent.setup()
    await user.type(dialog.getByLabelText('Statement'), ' More.')
    await user.click(dialog.getByRole('button', { name: 'Save and re-check' }))
    expect(onSave).toHaveBeenCalledWith({
      statement: `${proposal().statement} More.`,
      expected_statement: proposal().statement,
      discard_original: false,
    })
  })

  it('keeps the original wording unless the box is ticked', async () => {
    const { dialog, onSave } = subject()
    const user = userEvent.setup()
    await user.type(dialog.getByLabelText('Statement'), ' More.')
    await user.click(dialog.getByRole('checkbox'))
    await user.click(dialog.getByRole('button', { name: 'Save and re-check' }))
    expect(onSave.mock.calls[0]?.[0]).toMatchObject({ discard_original: true })
  })

  it('offers no discard option to someone who is not an admin', () => {
    const { dialog } = subject({ canDiscardOriginal: false })
    expect(dialog.queryByRole('checkbox')).not.toBeInTheDocument()
  })

  it('lets an admin discard the original wording without changing the statement', async () => {
    const { dialog, onSave } = subject({
      proposal: { ...proposal(), original_statement: 'First.' },
    })
    const user = userEvent.setup()
    expect(dialog.getByRole('button', { name: 'Save and re-check' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    await user.click(dialog.getByRole('checkbox'))
    await user.click(dialog.getByRole('button', { name: 'Save and re-check' }))
    expect(onSave.mock.calls[0]?.[0]).toMatchObject({ discard_original: true })
  })

  it('allows a title-only change', async () => {
    const { dialog } = subject()
    await userEvent.setup().type(dialog.getByLabelText('Title'), ' v2')
    expect(dialog.getByRole('button', { name: 'Save and re-check' })).toBeEnabled()
  })

  it('refuses a blank statement', async () => {
    const { dialog } = subject()
    const user = userEvent.setup()
    await user.clear(dialog.getByLabelText('Statement'))
    await user.type(dialog.getByLabelText('Statement'), '  \n ')
    expect(dialog.getByRole('button', { name: 'Save and re-check' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('keeps the draft and the original when the proposal refreshes underneath', async () => {
    const { dialog, onSave } = subject()
    const user = userEvent.setup()
    await user.type(dialog.getByLabelText('Statement'), ' Mine.')
    await user.click(dialog.getByRole('button', { name: 'Save and re-check' }))
    expect(onSave.mock.calls[0]?.[0].expected_statement).toBe(proposal().statement)
  })

  it('locks the fields and shows progress while saving', () => {
    const { dialog } = subject({ busy: true })
    expect(dialog.getByLabelText('Statement')).toBeDisabled()
    expect(dialog.getByRole('button', { name: 'Saving…' })).toHaveAttribute('aria-disabled', 'true')
  })

  it('cancels', async () => {
    const { dialog, onCancel } = subject()
    await userEvent.setup().click(dialog.getByRole('button', { name: 'Cancel' }))
    expect(onCancel).toHaveBeenCalled()
  })
})
