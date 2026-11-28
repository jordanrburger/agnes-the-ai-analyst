import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../../api/client'
import {
  alertsAt,
  expectAtField,
  expectFormLevel,
  fieldRefusal,
  json,
  renderWithQuery,
  stubRoutes,
} from '../../test-field-errors'
import { SHOW, WF_ID } from './testing/fixtures'
import { WebhookTriggerSection } from './WebhookTriggerSection'

const routes = stubRoutes()
const PATH = `/api/workflows/${WF_ID}/webhook-trigger`

async function turnOn(provider?: string) {
  routes.set(`GET ${PATH}`, () =>
    json({ declared: true, armed: false, rate_limit_per_hour: 60, max_concurrent_runs: 3 }),
  )
  const user = userEvent.setup()
  renderWithQuery(
    <WebhookTriggerSection api={createApiClient('csrf-test', 'http://localhost')} show={SHOW} />,
  )
  await user.click(await screen.findByRole('button', { name: 'Turn on…' }))
  if (provider) {
    await user.click(screen.getByLabelText('Who signs the calls'))
    await user.click(await screen.findByRole('option', { name: provider }))
    await user.type(screen.getByLabelText("Your sender's signing secret"), 'short')
  }
  await user.click(screen.getByRole('button', { name: 'Turn on' }))
}

describe('WebhookTriggerSection turn-on form', () => {
  it('shows a refusal about the hourly limit under that field, not under open runs', async () => {
    routes.set(`PUT ${PATH}`, () =>
      fieldRefusal('rate_limit_per_hour', 'Input should be less than or equal to 10000'),
    )
    await turnOn()
    await expectAtField(screen.getByLabelText('Most calls an hour (1 to 10,000)'))
    expect(alertsAt(screen.getByLabelText('Most open runs at once (1 to 50)'))).toEqual([])
  })

  it('shows a coded refusal of the secret under the secret', async () => {
    routes.set(`PUT ${PATH}`, () =>
      json(
        { detail: { error: 'invalid_secret', message: 'the secret must be 16 to 512 characters' } },
        422,
      ),
    )
    await turnOn('GitHub webhook (your GitHub secret)')
    await expectAtField(screen.getByLabelText("Your sender's signing secret"))
  })

  it('keeps a refusal that names no field at the form, readable', async () => {
    routes.set(`PUT ${PATH}`, () =>
      json({ detail: { error: 'vault_key_not_configured', message: 'set AGNES_VAULT_KEY' } }, 409),
    )
    await turnOn()
    await expectFormLevel(screen.getByLabelText('Most calls an hour (1 to 10,000)'))
  })
})
