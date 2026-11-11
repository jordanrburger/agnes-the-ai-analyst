import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { BranchItem, BranchList } from './BranchList'
import { ListRow } from './ListRow'

function Tree() {
  const [open, setOpen] = useState(false)
  const [loaded, setLoaded] = useState(false)
  return (
    <BranchList tree="root" label="Lines" onExpand={(_key, next) => setOpen(next)}>
      <BranchItem tree={{ key: 'ana', level: 1, setSize: 2, posInSet: 1, expanded: open }}>
        <ListRow card href="#ana" title="Ana" />
        {open && (
          <BranchList label="Under Ana" tree="group">
            <BranchItem tree={{ key: 'ben', level: 2, setSize: 2, posInSet: 1 }}>
              <ListRow card href="#ben" title="Ben" />
            </BranchItem>
            {loaded ? (
              <BranchItem tree={{ key: 'cleo', level: 2, setSize: 2, posInSet: 2 }}>
                <ListRow card href="#cleo" title="Cleo" />
              </BranchItem>
            ) : (
              <BranchItem tree={{ key: 'more:ana', level: 2, setSize: 2, posInSet: 2 }}>
                <ListRow title="Show 1 more" onClick={() => setLoaded(true)} />
              </BranchItem>
            )}
          </BranchList>
        )}
      </BranchItem>
      <BranchItem tree={{ key: 'eva', level: 1, setSize: 2, posInSet: 2 }}>
        <ListRow card href="#eva" title="Eva" />
      </BranchItem>
    </BranchList>
  )
}

describe('BranchList tree mode', () => {
  it('makes the row the one-tab-stop treeitem that the arrow keys move, open and close', () => {
    render(<Tree />)
    expect(screen.getByRole('tree', { name: 'Lines' })).toBeTruthy()
    const [ana, eva] = screen.getAllByRole('treeitem')
    expect(ana).toHaveAttribute('aria-level', '1')
    expect(ana).toHaveAttribute('aria-setsize', '2')
    expect(ana).toHaveAttribute('aria-expanded', 'false')
    expect(ana).toHaveAttribute('tabindex', '0')
    expect(eva).toHaveAttribute('tabindex', '-1')
    ana!.focus()
    fireEvent.keyDown(ana!, { key: 'ArrowRight' })
    expect(ana).toHaveAttribute('aria-expanded', 'true')
    expect(ana!.getAttribute('aria-owns')).toBe(screen.getByRole('group', { name: 'Under Ana' }).id)
    fireEvent.keyDown(ana!, { key: 'ArrowRight' })
    const ben = screen.getByRole('treeitem', { name: 'Ben' })
    expect(document.activeElement).toBe(ben)
    fireEvent.keyDown(ben, { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(ana)
    fireEvent.keyDown(ana!, { key: 'e' })
    expect(document.activeElement).toBe(screen.getByRole('treeitem', { name: 'Eva' }))
  })

  it('keeps focus in the tree when the focused item is replaced', () => {
    render(<Tree />)
    const ana = screen.getAllByRole('treeitem')[0]!
    ana.focus()
    fireEvent.keyDown(ana, { key: 'ArrowRight' })
    const more = screen.getByRole('treeitem', { name: 'Show 1 more' })
    more.focus()
    fireEvent.click(more)
    expect(document.activeElement).toBe(screen.getByRole('treeitem', { name: 'Cleo' }))
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(screen.getAllByRole('treeitem')[0])
  })
})
