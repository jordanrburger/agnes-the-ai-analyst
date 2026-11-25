import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { DirectoryPerson } from './model'
import { AgentRows, personMeta } from './PersonSections'

const person = {
  name: 'Plat One',
  email: 'plat1@test.com',
  user_id: 'u1',
  status: 'active',
  manager: { email: 'admin@test.com', name: 'Verify Admin', user_id: 'a1' },
  reports: [],
  agents: [],
  private_agent_count: 1,
  helped_count: null,
} as unknown as DirectoryPerson

describe('a person card with only a private agent', () => {
  it('counts no agent in the header, like the chart, the list and the API', () => {
    expect(personMeta(person)).toBe('Reports to Verify Admin')
  })

  it('keeps the private agent in its own line in the body', () => {
    render(<AgentRows person={person} />)
    expect(screen.getByText('1 private agent')).toBeTruthy()
  })

  it('counts the agents the viewer may see in the header', () => {
    const visible = {
      ...person,
      agents: [{ id: 'ag1', name: 'Desk', status: 'ready', needs: null }],
    } as unknown as DirectoryPerson
    expect(personMeta(visible)).toBe('Reports to Verify Admin · 1 agent')
  })
})

describe('a person card with more than six agents', () => {
  const names = ['Žofie Desk', 'Audit', 'Billing', 'Close', 'Digest', 'Expenses', 'Forecast']
  const many = {
    ...person,
    private_agent_count: 0,
    agents: names.map((name, i) => ({ id: `ag${i}`, name, status: 'ready', needs: null })),
  } as unknown as DirectoryPerson

  it('offers a quick filter that ignores case and accents', () => {
    render(<AgentRows person={many} />)
    fireEvent.change(screen.getByLabelText('Search agents'), { target: { value: 'ZOFIE desk' } })
    expect(screen.getByText('Žofie Desk')).toBeTruthy()
    expect(screen.queryByText('Billing')).toBeNull()
  })
})
