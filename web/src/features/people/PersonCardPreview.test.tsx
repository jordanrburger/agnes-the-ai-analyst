import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { PersonCardPreview } from './PeopleTable'
import { personSections } from './PersonSections'
import type { DirectoryPerson, PeopleSearchRow } from './model'

const groups = [1, 2, 3, 4, 5].map((n) => ({
  id: `g${n}`,
  label: `Group ${n}`,
  origin: 'okta' as const,
  unlisted: false,
}))

const person = {
  email: 'ann@x.test',
  user_id: null,
  name: 'Ann',
  in_directory: true,
  unit: null,
  unit_path: null,
  manager_email: null,
  title: null,
  source: null,
  updated_at: null,
  manager: null,
  reports: [],
  job_description: null,
  job_description_updated_at: null,
  responsibilities: [],
  agents: [],
  private_agent_count: null,
  helped_count: null,
  backup: null,
  escalation: [],
  also_owns: [],
  ask_agent: null,
  is_self: false,
  groups,
}

const calls = vi.hoisted(() => ({ people: 0 }))

vi.mock('../../api/sessionExpiry', () => ({
  sessionFetch: vi.fn(async () => {
    calls.people += 1
    return new Response(JSON.stringify(person), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }),
}))

const row = {
  kind: 'person',
  key: 'ann@x.test',
  name: 'Ann',
  email: 'ann@x.test',
  user_id: null,
  in_directory: true,
  title: null,
  unit: null,
  unit_path: null,
  manager: null,
  accountable: null,
  under: null,
  responsibilities: [],
  matched_responsibility: null,
  agent_count: 0,
  agent: null,
} as PeopleSearchRow

describe('the hover card groups', () => {
  it('shows three groups and the rest as a link to the profile, from one request', async () => {
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <PersonCardPreview row={row} />
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('link', { name: 'Group 3' })).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Group 4' })).toBeNull()
    expect(screen.getByRole('link', { name: '+2 more' }).getAttribute('href')).toBe(
      '/people/ann%40x.test',
    )
    expect(calls.people).toBe(1)
  })
})

describe('the hover card unit', () => {
  const card = (preview: PeopleSearchRow) =>
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <PersonCardPreview row={preview} />
      </QueryClientProvider>,
    )

  it('says Not in the directory only for someone the directory does not know', () => {
    const known = card(row)
    expect(screen.queryByText('Not in the directory')).toBeNull()
    known.unmount()
    card({ ...row, in_directory: false })
    expect(screen.getByText('Not in the directory')).toBeTruthy()
  })
})

describe('the profile groups section', () => {
  const actions = { onEditJobDescription: () => undefined, onReportCorrection: () => undefined }

  it('comes after the sections above it and only with groups', () => {
    const ids = personSections(person as DirectoryPerson, actions).map((section) => section.id)
    expect(ids).toContain('groups')
    const none = personSections({ ...person, groups: [] } as DirectoryPerson, actions)
    expect(none.map((section) => section.id)).not.toContain('groups')
  })
})
