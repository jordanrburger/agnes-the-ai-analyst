import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ListPaneHeader } from './ListPaneHeader'
import { ListPanePage } from './ListPanePage'
import { RecordTitle } from './RecordTitle'

describe('ListPanePage', () => {
  it('keeps the page title the only h1 and puts the list and the open record one level below it', () => {
    render(
      <ListPanePage
        header={{ title: 'Access' }}
        list={<ListPaneHeader title="People" />}
        pane={<RecordTitle>Dana Lee</RecordTitle>}
        recordOpen
      />,
    )
    expect(screen.getAllByRole('heading', { level: 1 }).map((h) => h.textContent)).toEqual([
      'Access',
    ])
    expect(screen.getByRole('heading', { level: 2, name: 'People' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Dana Lee' })).toBeInTheDocument()
  })

  it('leaves a list title the h1 when no page title sits above it', () => {
    render(<ListPaneHeader title="Agents" />)
    expect(screen.getByRole('heading', { level: 1, name: 'Agents' })).toBeInTheDocument()
  })
})
