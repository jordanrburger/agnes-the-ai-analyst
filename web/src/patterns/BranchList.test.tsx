import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { BranchItem, BranchList, useBranchTabIndex } from './BranchList'
import { ListRow } from './ListRow'

function Row({ name }: { name: string }) {
  const tabIndex = useBranchTabIndex()
  return <ListRow card href={`#${name}`} title={name} tabIndex={tabIndex} />
}

function Tree() {
  const [open, setOpen] = useState(false)
  return (
    <BranchList tree="root" label="Lines" onExpand={(_key, next) => setOpen(next)}>
      <BranchItem
        tree={{ key: 'ana', label: 'Ana', level: 1, setSize: 2, posInSet: 1, expanded: open }}
      >
        <Row name="Ana" />
        {open && (
          <BranchList label="Under Ana" tree="group">
            <BranchItem tree={{ key: 'ben', label: 'Ben', level: 2, setSize: 1, posInSet: 1 }}>
              <Row name="Ben" />
            </BranchItem>
          </BranchList>
        )}
      </BranchItem>
      <BranchItem tree={{ key: 'eva', label: 'Eva', level: 1, setSize: 2, posInSet: 2 }}>
        <Row name="Eva" />
      </BranchItem>
    </BranchList>
  )
}

describe('BranchList tree mode', () => {
  it('is one tab stop that the arrow keys move, open and close', () => {
    render(<Tree />)
    expect(screen.getByRole('tree', { name: 'Lines' })).toBeTruthy()
    const ana = screen.getByRole('treeitem', { name: 'Ana' })
    expect(ana).toHaveAttribute('aria-level', '1')
    expect(ana).toHaveAttribute('aria-setsize', '2')
    expect(ana).toHaveAttribute('aria-expanded', 'false')
    const [anaRow, evaRow] = screen.getAllByRole('link')
    expect(anaRow).toHaveAttribute('tabindex', '0')
    expect(evaRow).toHaveAttribute('tabindex', '-1')
    anaRow!.focus()
    fireEvent.keyDown(anaRow!, { key: 'ArrowRight' })
    expect(ana).toHaveAttribute('aria-expanded', 'true')
    fireEvent.keyDown(anaRow!, { key: 'ArrowRight' })
    const benRow = screen.getByRole('link', { name: 'Ben' })
    expect(document.activeElement).toBe(benRow)
    fireEvent.keyDown(benRow, { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(anaRow)
    fireEvent.keyDown(anaRow!, { key: 'End' })
    expect(document.activeElement).toBe(screen.getByRole('link', { name: 'Eva' }))
    expect(screen.getByRole('link', { name: 'Eva' })).toHaveAttribute('tabindex', '0')
  })
})
