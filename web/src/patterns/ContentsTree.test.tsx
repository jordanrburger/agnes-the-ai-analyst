import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ContentsTree, type ContentsItem } from './ContentsTree'

const items: ContentsItem[] = [
  {
    id: 'root',
    label: 'Finance handbook',
    onPath: true,
    children: [
      { id: 'loose', label: 'Team policies', href: '/t', group: null },
      { id: 'q3', label: 'Q3 review', href: '/q3', group: 'Reviews' },
      { id: 'pages', label: 'Per diem rates', href: '/p', group: undefined },
      {
        id: 'secret',
        label: 'Salary bands',
        group: 'Reviews',
        locked: { action: { label: 'Request access', href: '/ask' } },
        children: [{ id: 'hidden', label: 'Never shown' }],
      },
      {
        id: 'current',
        label: 'Travel rules',
        current: true,
        group: 'Policies',
      },
    ],
  },
]

describe('ContentsTree', () => {
  it('lists the lead items first, named groups next, ungrouped items last', () => {
    render(<ContentsTree label="Contents" items={items} />)
    const text = screen.getByRole('navigation', { name: 'Contents' }).textContent ?? ''
    expect(text.indexOf('Per diem rates')).toBeLessThan(text.indexOf('Reviews'))
    expect(text.indexOf('Reviews')).toBeLessThan(text.indexOf('Policies'))
    expect(text.indexOf('Policies')).toBeLessThan(text.indexOf('Other documents'))
    expect(text.indexOf('Other documents')).toBeLessThan(text.indexOf('Team policies'))
  })

  it('starts every branch closed except the path to the current item when collapsed', () => {
    const tree: ContentsItem[] = [
      { id: 'a/', label: 'assets', children: [{ id: 'a/logo.svg', label: 'logo.svg' }] },
      {
        id: 'src/',
        label: 'src',
        onPath: true,
        children: [{ id: 'src/app.py', label: 'app.py', current: true }],
      },
    ]
    render(<ContentsTree label="Files" items={tree} collapsed />)
    expect(screen.queryByText('logo.svg')).toBeNull()
    expect(screen.getByText('app.py')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'assets' }))
    const folder = screen.getByRole('treeitem', { name: /assets/ })
    expect(folder.getAttribute('aria-expanded')).toBe('true')
    expect(document.activeElement).toBe(folder)
    fireEvent.keyDown(folder, { key: 'ArrowDown' })
    expect((document.activeElement as HTMLElement).textContent).toContain('logo.svg')
  })

  it('marks the current item and does not link it', () => {
    render(<ContentsTree label="Contents" items={items} />)
    const here = screen.getByText('Travel rules').closest('[aria-current="page"]')
    expect(here).not.toBeNull()
    expect(screen.queryByRole('link', { name: 'Travel rules' })).toBeNull()
  })

  it('shows a locked item as its title and one access action, nothing under it', () => {
    render(<ContentsTree label="Contents" items={items} />)
    expect(screen.queryByRole('link', { name: 'Salary bands' })).toBeNull()
    expect(screen.getByRole('link', { name: 'Request access' }).getAttribute('href')).toBe('/ask')
    expect(screen.queryByText('Never shown')).toBeNull()
  })

  it('moves, collapses, expands and opens with the keyboard as a tree', () => {
    const went: string[] = []
    render(<ContentsTree label="Contents" items={items} onNavigate={(href) => went.push(href)} />)
    const tree = screen.getByRole('tree', { name: 'Contents' })
    const here = within(tree).getByRole('treeitem', { name: /Travel rules/ })
    expect(here.tabIndex).toBe(0)
    here.focus()
    fireEvent.keyDown(here, { key: 'Home' })
    const root = within(tree).getAllByRole('treeitem')[0]!
    expect(document.activeElement).toBe(root)
    fireEvent.keyDown(root, { key: 'ArrowLeft' })
    expect(root.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByText('Q3 review')).toBeNull()
    fireEvent.keyDown(root, { key: 'ArrowRight' })
    expect(root.getAttribute('aria-expanded')).toBe('true')
    fireEvent.keyDown(root, { key: 'ArrowRight' })
    const first = document.activeElement as HTMLElement
    expect(first.textContent).toContain('Per diem rates')
    expect(first.tabIndex).toBe(0)
    expect(root.tabIndex).toBe(-1)
    fireEvent.keyDown(first, { key: 'ArrowDown' })
    const next = document.activeElement as HTMLElement
    expect(next.textContent).toContain('Q3 review')
    fireEvent.keyDown(next, { key: 'Enter' })
    expect(went).toEqual(['/q3'])
    fireEvent.keyDown(next, { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(root)
  })

  it('selects in place, marks unpublished changes and routes links through onNavigate', () => {
    const chosen: string[] = []
    const went: string[] = []
    render(
      <ContentsTree
        label="Contents"
        onNavigate={(href) => went.push(href)}
        items={[
          {
            id: 'doc',
            label: 'Finance handbook',
            current: true,
            children: [
              {
                id: 'p1',
                label: 'Expense policy',
                changed: true,
                onSelect: () => chosen.push('p1'),
                action: <button type="button">Move Expense policy</button>,
              },
              { id: 'other', label: 'Q3 review', href: '/artifacts/q3' },
            ],
          },
        ]}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Expense policy' }))
    expect(chosen).toEqual(['p1'])
    expect(screen.getByText('Unpublished changes')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Move Expense policy' })).toBeTruthy()
    fireEvent.click(screen.getByRole('link', { name: 'Q3 review' }))
    expect(went).toEqual(['/artifacts/q3'])
  })
})
