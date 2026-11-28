import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../../api/client'
import {
  expectAtField,
  fieldRefusal,
  json,
  renderWithQuery,
  stubRoutes,
} from '../../test-field-errors'
import { standingApi } from './standing'
import { StandingInstructions } from './StandingInstructions'

const routes = stubRoutes()
const LIST = '/api/v1/agents/ag1/standing-instructions'

function mount() {
  routes.set(`GET ${LIST}`, () =>
    json({
      data: [
        {
          id: 'i1',
          revision_id: 'rev1',
          text: 'Answer in Czech.',
          shared: false,
          shared_outdated: false,
          source: 'web',
          created_at: '2026-11-01T09:00:00Z',
          updated_at: '2026-11-01T09:00:00Z',
        },
      ],
      is_agent_owner: true,
      limits: { chars: 16, count: 1, max_chars: 20000, max_count: 50 },
      shared_with_you: [],
      source: 'server',
    }),
  )
  renderWithQuery(
    <StandingInstructions
      api={standingApi(createApiClient('csrf-test', 'http://localhost'))}
      agentId="ag1"
    />,
  )
}

async function add(text: string) {
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Add an instruction'), text)
  await user.click(screen.getByRole('button', { name: 'Add' }))
}

describe('StandingInstructions', () => {
  it('shows a refusal of a new instruction under its field', async () => {
    mount()
    routes.set(`POST ${LIST}`, () =>
      fieldRefusal('text', 'String should have at most 4000 characters'),
    )
    await add('Answer in Czech, always.')
    await expectAtField(
      screen.getByLabelText('Add an instruction'),
      'String should have at most 4000 characters.',
    )
  })

  it('shows a coded refusal of an edit under the instruction text', async () => {
    mount()
    routes.set(`PATCH ${LIST}/i1`, () => json({ detail: { code: 'instruction_too_long' } }, 422))
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Edit' }))
    await user.type(screen.getByLabelText('Instruction text'), ' Always.')
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    await expectAtField(
      screen.getByLabelText('Instruction text'),
      'That instruction is too long. Shorten it.',
    )
  })

  it('keeps a refusal that names no field readable at the form', async () => {
    mount()
    routes.set(`POST ${LIST}`, () => json({ detail: { code: 'too_many_instructions' } }, 409))
    await add('Answer in Czech, always.')
    expect(
      await screen.findByText(
        'You have reached the limit of instructions for this agent. Remove one first.',
      ),
    ).toBeInTheDocument()
  })
})
