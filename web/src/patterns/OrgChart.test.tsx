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
  it('opens a collapsed card with ArrowRight, then moves into the first child once it has loaded', async () => {
    render(<Chart />)
    const ana = screen.getAllByRole('treeitem')[0]!
    ana.focus()
    fireEvent.keyDown(ana, { key: 'ArrowRight' })
    expect(ana).toHaveAttribute('aria-expanded', 'true')
    await screen.findByRole('treeitem', { name: 'Ben' })
    fireEvent.keyDown(ana, { key: 'ArrowRight' })
    expect(document.activeElement).toBe(screen.getByRole('treeitem', { name: 'Ben' }))
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' })
    expect(document.activeElement).toBe(screen.getByRole('treeitem', { name: 'Cleo' }))
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(ana)
  })

  it('does nothing on ArrowRight for a card with nobody under it', async () => {
    render(<Chart />)
    const ana = screen.getAllByRole('treeitem')[0]!
    ana.focus()
    fireEvent.keyDown(ana, { key: 'ArrowRight' })
    await screen.findByRole('treeitem', { name: 'Ben' })
    const ben = screen.getByRole('treeitem', { name: 'Ben' })
    ben.focus()
    fireEvent.keyDown(ben, { key: 'ArrowRight' })
    expect(document.activeElement).toBe(ben)
  })

  it('moves into the loading item when ArrowRight is pressed again before the branch arrives', async () => {
    render(<Chart />)
    const ana = screen.getAllByRole('treeitem')[0]!
    ana.focus()
    fireEvent.keyDown(ana, { key: 'ArrowRight' })
    fireEvent.keyDown(ana, { key: 'ArrowRight' })
    expect(document.activeElement).toHaveAccessibleName('Loading Ana')
    await screen.findByRole('treeitem', { name: 'Ben' })
    expect(document.activeElement).toBe(screen.getByRole('treeitem', { name: 'Ben' }))
  })
})
