import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../../api/client'
import {
  expectAtField,
  expectFormLevel,
  fieldRefusal,
  json,
  renderWithQuery,
  stubRoutes,
} from '../../test-field-errors'
import { decisionsApi } from './api'
import { useDecisionActions } from './actions'
import type { Decision } from './types'

const routes = stubRoutes()

const DECISION: Decision = {
  binding: true,
  can_confirm: false,
  can_manage: true,
  confirmed_at: '2026-10-03T09:00:00Z',
  decided_at: '2026-10-03T09:00:00Z',
  decided_by_name: 'Olga Petrova',
  decided_by_user_id: 'u-olga',
  domain_id: null,
  domain_name: 'Finance',
  id: 'd1',
  question_key: null,
  rationale: null,
  reaffirmed_at: null,
  reaffirmed_by: null,
  recorded_at: '2026-10-03T09:00:00Z',
  recorded_by: 'u-olga',
  reject_note: null,
  rejected_at: null,
  rejected_by: null,
  request_id: null,
  retire_reason: null,
  retired_at: null,
  retired_by: null,
  review_by: null,
  review_overdue: false,
  settles: [],
  settles_count: 0,
  source_refs: [],
  statement: 'Plans use a February fiscal year.',
  status: 'active',
  superseded_at: null,
  supersedes: null,
  supersedes_id: null,
  title: 'Fiscal year starts 1 February',
}

const Harness = () => {
  const { menu, dialog } = useDecisionActions(
    decisionsApi(createApiClient('csrf-test', 'http://localhost')),
    DECISION,
    'u-olga',
  )
  return (
    <>
      {menu?.map((item) => (
        <button key={item.label} type="button" onClick={item.onSelect}>
          {item.label}
        </button>
      ))}
      {dialog}
    </>
  )
}

async function act(label: string, fill?: { field: string; text: string }) {
  const user = userEvent.setup()
  renderWithQuery(<Harness />)
  await user.click(screen.getByRole('button', { name: `${label}…` }))
  if (fill) await user.type(await screen.findByLabelText(fill.field), fill.text)
  await user.click(await screen.findByRole('button', { name: label }))
}

describe('decision action dialog', () => {
  it('shows a refusal about the reason under the reason', async () => {
    routes.set('POST /api/decisions/d1/retirement', () =>
      fieldRefusal('reason', 'String should have at most 1000 characters'),
    )
    await act('Retire', { field: 'Reason', text: 'Replaced by the new plan' })
    await expectAtField(screen.getByLabelText('Reason'))
  })

  it('keeps a refusal that names no field in the dialog, readable', async () => {
    routes.set('POST /api/decisions/d1/reaffirmation', () =>
      json({ detail: { code: 'not_active' } }, 409),
    )
    await act('Reaffirm')
    await expectFormLevel(screen.getByLabelText('Next review by'))
  })

  it('keeps a pending save guarded when the dialog is cancelled and reopened', async () => {
    let release: () => void = () => undefined
    routes.set(
      'POST /api/decisions/d1/reaffirmation',
      () => new Promise<Response>((resolve) => (release = () => resolve(json(DECISION)))),
    )
    const user = userEvent.setup()
    renderWithQuery(<Harness />)
    await user.click(screen.getByRole('button', { name: 'Reaffirm…' }))
    await user.click(await screen.findByRole('button', { name: 'Reaffirm' }))
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    await user.click(screen.getByRole('button', { name: 'Reaffirm…' }))
    expect(await screen.findByRole('button', { name: /Saving/ })).toBeDisabled()
    release()
  })
})
