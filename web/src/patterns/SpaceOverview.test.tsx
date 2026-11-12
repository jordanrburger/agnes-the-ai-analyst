import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SpaceOverview, type SpaceOverviewGroup } from './SpaceOverview'

const groups: SpaceOverviewGroup[] = [
  {
    key: 'policies',
    label: 'Policies',
    items: [
      { id: 'a1', title: 'Expense policy 2026', href: '/artifacts/a1?space=s', cover: '/c.png' },
    ],
  },
  {
    key: 'reviews',
    label: 'Reviews',
    items: [{ id: 'a2', title: 'Q3 review', href: '/artifacts/a2' }],
  },
]

const base = {
  title: 'Finance handbook',
  groups,
  state: 'ready' as const,
  search: { value: '', onChange: () => undefined },
}

describe('SpaceOverview', () => {
  it('groups the documents and opens one inside the app', () => {
    const onOpen = vi.fn()
    render(<SpaceOverview {...base} layout="cards" onOpen={onOpen} />)
    expect(screen.getByText('Policies')).toBeTruthy()
    expect(screen.getByText('Reviews')).toBeTruthy()
    fireEvent.click(screen.getByText('Expense policy 2026'))
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: 'a1' }))
  })

  it('falls back to a drawn cover when the image fails', () => {
    const { container } = render(<SpaceOverview {...base} layout="cards" />)
    const img = container.querySelector('img')!
    fireEvent.error(img)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelectorAll('[data-artifact-cover]').length).toBe(2)
  })

  it('reports the filter to its owner and offers more', () => {
    const onChange = vi.fn()
    const onClick = vi.fn()
    render(
      <SpaceOverview
        {...base}
        layout="list"
        search={{ value: '', onChange }}
        more={{ onClick, busy: false }}
        notice="Some connected artifacts are unavailable."
      />,
    )
    fireEvent.change(screen.getByLabelText('Filter documents'), { target: { value: 'q3' } })
    expect(onChange).toHaveBeenCalledWith('q3')
    fireEvent.click(screen.getByRole('button', { name: 'Show more documents' }))
    expect(onClick).toHaveBeenCalled()
    expect(screen.getByText('Some connected artifacts are unavailable.')).toBeTruthy()
  })

  it('counts documents the reader cannot open and leaves them out of in-app navigation', () => {
    const onOpen = vi.fn()
    render(
      <SpaceOverview
        {...base}
        layout="cards"
        onOpen={onOpen}
        groups={[
          {
            key: 'all',
            label: '',
            items: [
              { id: 'a1', title: 'Expense policy 2026', href: '/artifacts/a1' },
              {
                id: 'l1',
                title: 'Board pack',
                href: 'https://agnes.example.com/artifacts-access?share=s1',
                locked: true,
                meta: 'Request access',
              },
              { id: 'l2', title: 'Payroll', href: '', locked: true },
            ],
          },
        ]}
      />,
    )
    expect(screen.getByText('3 documents · 2 you can’t open')).toBeTruthy()
    expect(screen.queryByRole('link', { name: /Payroll/ })).toBeNull()
    fireEvent.click(screen.getByRole('link', { name: /Board pack/ }))
    expect(onOpen).not.toHaveBeenCalled()
  })
})
