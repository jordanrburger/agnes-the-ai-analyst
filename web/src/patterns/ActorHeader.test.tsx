import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ActorHeader } from './ActorHeader'
import { SplitPaneContext } from './PaneHost'

describe('ActorHeader', () => {
  it('names the actor and says its status, owner and reach on one line', () => {
    render(
      <ActorHeader
        face={<span />}
        name="Monthly close checker"
        status={{ tone: 'failed' }}
        meta={['Yours', 'Shared with Finance']}
      />,
    )
    const heading = screen.getByRole('heading', { level: 1, name: 'Monthly close checker' })
    const line = heading.nextElementSibling as HTMLElement
    expect(line).toHaveTextContent('Failed · Yours · Shared with Finance')
    expect(within(line).getAllByText('Failed')).toHaveLength(1)
  })

  it('puts the menu behind one ⋯ button after the primary action', () => {
    render(
      <ActorHeader
        face={<span />}
        name="Monthly close checker"
        primaryAction={<button type="button">Start chat</button>}
        menu={[{ label: 'Edit', href: '/edit' }]}
        menuLabel="Actions for Monthly close checker"
      />,
    )
    const buttons = screen.getAllByRole('button')
    expect(buttons.map((b) => b.textContent || b.getAttribute('aria-label'))).toEqual([
      'Start chat',
      'Actions for Monthly close checker',
    ])
  })

  it('names the actor with an h2 beside a list, under the list page title', () => {
    render(
      <SplitPaneContext.Provider value={true}>
        <ActorHeader face={<span />} name="Partner deal-desk" />
      </SplitPaneContext.Provider>,
    )
    expect(screen.getByRole('heading', { level: 2, name: 'Partner deal-desk' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 1 })).toBeNull()
  })

  it('leaves out the action row and the meta line when there is nothing to say or do', () => {
    render(<ActorHeader face={<span />} name="Partner deal-desk" />)
    const heading = screen.getByRole('heading', { level: 1, name: 'Partner deal-desk' })
    expect(heading.nextElementSibling).toBeNull()
    expect(screen.queryByRole('button')).toBeNull()
  })
})
