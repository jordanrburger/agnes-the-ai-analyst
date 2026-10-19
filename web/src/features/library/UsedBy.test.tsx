import { TooltipProvider } from '@keboola/design'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { FactList } from '../../patterns'
import { drawerFacts } from './LibraryDrawer'
import { entry, row } from './fixtures'
import { childEntries, entriesOf, type Entry, type LibrarySection } from './types'
import { UsedBy } from './UsedBy'

const agents = [
  { id: 'ag_1', name: 'Finance helper' },
  { id: 'ag_2', name: 'Support triage' },
  { id: 'ag_3', name: 'Board prep' },
  { id: 'ag_4', name: 'Churn watch' },
  { id: 'ag_5', name: 'Weekly digest' },
]

const HANDLERS = { instanceName: 'Agnes', onShare: () => {}, onMakePrivate: () => {} }

function renderFacts(usedBy: typeof agents | null | undefined) {
  render(
    <TooltipProvider>
      <FactList layout="properties" facts={drawerFacts(entry('c1', {}, { usedBy }), HANDLERS)} />
    </TooltipProvider>,
  )
}

describe('Used by in the Library details panel', () => {
  it('lists the agents that use the item as links to each agent', () => {
    renderFacts(agents.slice(0, 2))
    const list = screen.getByRole('list', { name: 'Agents that use it' })
    expect(within(list).getByRole('link', { name: 'Finance helper' })).toHaveAttribute(
      'href',
      '/agents?open=ag_1',
    )
    expect(within(list).getByRole('link', { name: 'Support triage' })).toHaveAttribute(
      'href',
      '/agents?open=ag_2',
    )
    expect(screen.getByText('Used by')).toBeInTheDocument()
  })

  it('says when no agent uses it, with nothing else to do', () => {
    renderFacts([])
    expect(screen.getByText('Used by')).toBeInTheDocument()
    expect(screen.getByText('No agent uses it yet')).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.queryByRole('list', { name: 'Agents that use it' })).toBeNull()
    expect(screen.queryByRole('button', { name: /more|agent/i })).toBeNull()
  })

  it('leaves the line out for a kind an agent cannot be given', () => {
    renderFacts(null)
    expect(screen.queryByText('Used by')).toBeNull()
  })

  it('folds a long list behind +N more and opens it in place', async () => {
    render(<UsedBy agents={agents} />)
    expect(screen.getAllByRole('link')).toHaveLength(3)
    await userEvent.click(screen.getByRole('button', { name: '+2 more' }))
    expect(screen.getAllByRole('link')).toHaveLength(5)
    expect(screen.getByRole('button', { name: 'Show fewer' })).toBeInTheDocument()
  })
})

describe('used_by on Library entries', () => {
  it('comes from the row and passes from a folder to its files', () => {
    const section = {
      key: 'files',
      tab: 'knowledge',
      label: 'Files',
      count: 1,
      rows: [{ ...row('c1', { is_folder: true }), used_by: agents.slice(0, 1) }],
    } as LibrarySection
    const [folder] = entriesOf(section) as [Entry]
    expect(folder.usedBy).toEqual(agents.slice(0, 1))
    const [file] = childEntries(folder, [
      { id: 'f1', name: 'a.md', detail_path: '/library/c1/f1', page: folder.page },
    ]) as [Entry]
    expect(file.usedBy).toEqual(agents.slice(0, 1))
  })
})
