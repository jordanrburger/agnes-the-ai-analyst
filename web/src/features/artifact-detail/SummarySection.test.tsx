import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../../api/client'
import {
  alertsAt,
  expectAtField,
  expectFormLevel,
  json,
  renderWithQuery,
  stubRoutes,
} from '../../test-field-errors'
import { artifactDetailApi, type PageContext } from './api'
import { SummarySection } from './SummarySection'

const routes = stubRoutes()

const context: PageContext = {
  settings_redesign_enabled: false,
  quick_share_enabled: false,
  guests_enabled: false,
  knowledge_spaces_enabled: false,
  confluence_import_enabled: false,
  imported_first: false,
  space_reader_enabled: false,
  is_space: false,
  has_pages: false,
  shared_people_count: 0,
  level: 'owner',
  is_owner: true,
  is_page_admin: false,
  owner_label: 'Dana',
  threads_open: 0,
  can_edit_summary: true,
  summary_ai_available: false,
  tags_link_to_list: false,
  public_links: true,
  chat_switch: false,
  reach: { who: { text: 'Only Dana' }, data: { text: 'No live data.' }, checks: [], ok: true },
}

function mount() {
  renderWithQuery(
    <SummarySection
      client={artifactDetailApi(createApiClient('csrf-test', 'http://localhost'))}
      artifact={{ id: 'a1', content_kind: 'document', head_version: 2, head_keywords: [] }}
      context={context}
      onSaved={() => undefined}
      onNavigate={() => undefined}
    />,
  )
}

async function saveTags(tags: string) {
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: 'Add tags' }))
  await user.type(screen.getByLabelText('Tags'), tags)
  await user.click(screen.getByRole('button', { name: 'Save tags' }))
}

describe('SummarySection tags form', () => {
  it('shows the refusal of a tag under the Tags field', async () => {
    mount()
    routes.set('PATCH /api/artifacts/a1/versions/2/summary', () =>
      json(
        {
          detail: {
            error: 'invalid_content',
            message: "'data' is too generic to be a public tag; choose a more specific word",
          },
        },
        400,
      ),
    )
    await saveTags('data')
    await expectAtField(screen.getByLabelText('Tags'))
  })

  it('keeps a refusal it cannot tie to one of two sent fields at the form', async () => {
    mount()
    routes.set('PATCH /api/artifacts/a1/versions/2/summary', () =>
      json(
        { detail: { error: 'invalid_content', message: 'a keyword is over 40 characters' } },
        400,
      ),
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Add tags' }))
    await user.type(screen.getByLabelText('Tags'), 'revenue')
    await user.click(screen.getByRole('button', { name: 'Add summary' }))
    await user.type(screen.getByLabelText('Summary'), 'Q3 by region.')
    await user.click(screen.getByRole('button', { name: 'Save summary' }))
    await expectFormLevel(screen.getByLabelText('Tags'))
    expect(alertsAt(screen.getByLabelText('Summary'))).toEqual([])
  })
})
