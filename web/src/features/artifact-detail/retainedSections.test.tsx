import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DetailPage, type DetailSection } from '../../patterns'
import { retainedSectionOpen } from './model'

const MEMORY_KEYS: Readonly<Record<string, string>> = {
  'pd-summary': 'artifact-summary',
  lifecycle: 'artifact-settings',
}

function RedesignedDetail() {
  const [view, setView] = useState<'overview' | 'settings'>('overview')
  const [chosen, setChosen] = useState<Record<string, boolean>>({})
  const byView: Record<string, DetailSection[]> = {
    overview: [{ id: 'pd-summary', title: 'Summary', body: <p>Summary body</p> }],
    settings: [
      {
        id: 'lifecycle',
        title: 'Publication',
        body: <input aria-label="Valid until" defaultValue="2026-12-31" />,
      },
    ],
  }
  return (
    <DetailPage
      query={{ isPending: false, isError: false, data: { id: 'a1' } }}
      header={() => ({ eyebrow: 'Artifact', title: 'Plan' })}
      loading={<p>Loading</p>}
      failed={<p>Failed</p>}
      notFound={<p>Not found</p>}
      rememberSections
      sectionMemoryKey={(id) => MEMORY_KEYS[id] ?? id}
      notes={() => (
        <button
          onClick={() => setView((current) => (current === 'overview' ? 'settings' : 'overview'))}
        >
          Switch view
        </button>
      )}
      sections={() =>
        Object.entries(byView).flatMap(([name, members]) =>
          members.map((section) => ({
            ...section,
            hidden: name !== view,
            collapsible: 'closed' as const,
            open: retainedSectionOpen(chosen, section.id, window.location.hash.slice(1)),
            onOpenChange: (open: boolean) =>
              setChosen((current) => ({ ...current, [section.id]: open })),
          })),
        )
      }
    />
  )
}

describe('artifact detail sections with the settings redesign', () => {
  beforeEach(() => window.localStorage.clear())
  afterEach(() => window.history.replaceState(null, '', window.location.pathname))

  it('reopens a section the reader expanded after the page is loaded again', async () => {
    const first = render(<RedesignedDetail />)
    expect(screen.queryByText('Summary body')).not.toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: /Summary/ }))
    expect(window.localStorage.getItem('agnes.section.artifact-summary')).toBe('open')
    first.unmount()
    render(<RedesignedDetail />)
    expect(screen.getByText('Summary body')).toBeVisible()
  })

  it('opens the section the link points to over a remembered closed choice', () => {
    window.localStorage.setItem('agnes.section.artifact-summary', 'closed')
    window.history.replaceState(null, '', '#pd-summary')
    render(<RedesignedDetail />)
    expect(screen.getByText('Summary body')).toBeVisible()
  })

  it('keeps a draft in a hidden view while the reader works in another view', async () => {
    const user = userEvent.setup()
    render(<RedesignedDetail />)
    await user.click(screen.getByRole('button', { name: 'Switch view' }))
    await user.click(screen.getByRole('button', { name: /Publication/ }))
    const field = screen.getByRole('textbox', { name: 'Valid until' })
    await user.clear(field)
    await user.type(field, '2027-01-31')
    await user.click(screen.getByRole('button', { name: 'Switch view' }))
    expect(screen.queryByRole('textbox', { name: 'Valid until' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Switch view' }))
    expect(screen.getByRole('textbox', { name: 'Valid until' })).toHaveValue('2027-01-31')
  })
})
