import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { OrgChart, type OrgChartNode, type OrgChartTree } from './OrgChart'

function card(id: string, title: string, childCount: number, missing = 0): OrgChartNode {
  return {
    id,
    title,
    childCount,
    missing,
    href: `#${id}`,
    toggleLabel: `Under ${title}`,
    groupLabel: `Under ${title}`,
    loadingLabel: `Loading ${title}`,
    moreLabel: `Show more under ${title}`,
  }
}

function Chart() {
  const [loaded, setLoaded] = useState(false)
  const [opened, setOpened] = useState(false)
  const nodes = [
    card('ana', 'Ana', 2, loaded ? 0 : 2),
    card('ben', 'Ben', 0),
    card('cleo', 'Cleo', 0),
  ]
  const tree: OrgChartTree = {
    nodes: new Map(nodes.map((node) => [node.id, node])),
    children: new Map(loaded ? [['ana', ['ben', 'cleo']]] : []),
    roots: ['ana'],
  }
  return (
    <OrgChart
      label="Lines"
      tree={tree}
      isOpen={(id) => id === 'ana' && opened}
      onToggle={(id, open) => {
        if (id !== 'ana') return
        setOpened(open)
        if (open) setTimeout(() => setLoaded(true), 0)
      }}
      onLoadMore={() => undefined}
      loading={new Set(opened && !loaded ? ['ana'] : [])}
      failed={new Map()}
      retryLabel="Press Enter to try again."
      path={new Set()}
      active="ana"
      resetKey="k"
    />
  )
}

describe('OrgChart keyboard', () => {
  it('opens a closed card with ArrowDown, lands on the loading item, then on the first report', async () => {
    render(<Chart />)
    const ana = screen.getAllByRole('treeitem')[0]!
    ana.focus()
    fireEvent.keyDown(ana, { key: 'ArrowDown' })
    expect(ana).toHaveAttribute('aria-expanded', 'true')
    expect(document.activeElement).toHaveAccessibleName('Loading Ana')
    await screen.findByRole('treeitem', { name: 'Ben' })
    expect(document.activeElement).toBe(screen.getByRole('treeitem', { name: 'Ben' }))
  })

  it('goes Up to the manager and Left and Right between siblings', async () => {
    render(<Chart />)
    const ana = screen.getAllByRole('treeitem')[0]!
    ana.focus()
    fireEvent.keyDown(ana, { key: 'ArrowDown' })
    await screen.findByRole('treeitem', { name: 'Ben' })
    const ben = screen.getByRole('treeitem', { name: 'Ben' })
    fireEvent.keyDown(ben, { key: 'ArrowRight' })
    expect(document.activeElement).toBe(screen.getByRole('treeitem', { name: 'Cleo' }))
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowRight' })
    expect(document.activeElement).toBe(screen.getByRole('treeitem', { name: 'Cleo' }))
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(ben)
    fireEvent.keyDown(ben, { key: 'ArrowUp' })
    expect(document.activeElement).toBe(ana)
  })

  it('stays put on ArrowDown for a card with nobody under it and closes an open card with Shift+ArrowUp', async () => {
    render(<Chart />)
    const ana = screen.getAllByRole('treeitem')[0]!
    ana.focus()
    fireEvent.keyDown(ana, { key: 'ArrowDown' })
    await screen.findByRole('treeitem', { name: 'Ben' })
    const ben = screen.getByRole('treeitem', { name: 'Ben' })
    ben.focus()
    fireEvent.keyDown(ben, { key: 'ArrowDown' })
    expect(document.activeElement).toBe(ben)
    ana.focus()
    fireEvent.keyDown(ana, { key: 'ArrowUp', shiftKey: true })
    expect(ana).toHaveAttribute('aria-expanded', 'false')
  })
})
