import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ResourceChip, ResourceGroup } from './ResourceChip'

describe('ResourceChip', () => {
  it('is a link to the object when it has a page', () => {
    render(<ResourceChip kind="data" name="Sales pipeline" href="/catalog/p/pipeline" />)
    expect(screen.getByRole('link', { name: 'Sales pipeline' })).toHaveAttribute(
      'href',
      '/catalog/p/pipeline',
    )
  })

  it('downloads a file in place when asked to', () => {
    render(<ResourceChip kind="data" name="close.csv" href="/files/close.csv" download />)
    expect(screen.getByRole('link', { name: /close\.csv/ })).toHaveAttribute(
      'download',
      'close.csv',
    )
  })

  it('wears a specific agent’s avatar instead of the agent glyph', () => {
    const { container } = render(
      <ResourceChip
        kind="agent"
        name="Finance helper"
        avatarSeed="ag_1"
        href="/agents?open=ag_1"
      />,
    )
    expect(container.querySelector('[data-agent-avatar-family="agent"]')).not.toBeNull()
    expect(container.querySelector('.resource-chip__glyph')).toBeNull()
  })

  it('is plain text without a page', () => {
    const { container } = render(<ResourceChip kind="skill" name="Forecasting" />)
    expect(screen.queryByRole('link')).toBeNull()
    expect(container.querySelector('span.resource-chip')).toHaveTextContent('Forecasting')
    expect(container.querySelector('span.resource-chip')).not.toHaveAttribute('tabindex')
  })

  it('says its state in words and links a broken chip to its fix', () => {
    render(
      <ResourceChip
        kind="connection"
        name="Linear"
        href="/connections/linear"
        state="warning"
        stateLabel="Not connected for you: connect it"
        fixHref="/me/connections?source=linear"
      />,
    )
    const link = screen.getByRole('link', { name: 'Linear: Not connected for you: connect it' })
    expect(link).toHaveAttribute('href', '/me/connections?source=linear')
    expect(link).toHaveAttribute('data-state', 'warning')
  })

  it('lets a keyboard reach the explanation on a static chip', () => {
    const { container } = render(
      <ResourceChip
        kind="collection"
        name="1 collection you can’t see"
        state="pending"
        stateLabel="Ask Dana or an admin for access."
      />,
    )
    const chip = container.querySelector('.resource-chip')
    expect(chip).toHaveAttribute('tabindex', '0')
    expect(chip).toHaveTextContent('Ask Dana or an admin for access.')
  })

  it('draws a logo instead of the kind glyph when given one', () => {
    const { container } = render(
      <ResourceChip
        kind="connection"
        name="Linear"
        logo={{ src: '/static/icons/mcp/linear.svg' }}
      />,
    )
    expect(container.querySelector('img')).toHaveAttribute('src', '/static/icons/mcp/linear.svg')
    expect(container.querySelector('.resource-chip__glyph')).toBeNull()
  })
})

describe('ResourceChip acting as someone', () => {
  it('names whose account it uses, calmly and without a link', () => {
    const { container } = render(
      <ResourceChip
        kind="connection"
        name="Keboola"
        href="/connections/keboola"
        actsAs="Dana"
        stateLabel="Keboola uses Dana’s account: anything you change through this agent happens under Dana’s account."
      />,
    )
    expect(screen.queryByRole('link')).toBeNull()
    const chip = container.querySelector('.resource-chip')!
    expect(chip).toHaveAttribute('data-state', 'ok')
    expect(chip).toHaveAttribute('tabindex', '0')
    expect(chip).toHaveTextContent('Keboola')
    expect(chip).toHaveTextContent('as Dana')
    expect(chip).toHaveTextContent(
      'Keboola uses Dana’s account: anything you change through this agent happens under Dana’s account.',
    )
  })
})

describe('ResourceChip acting as someone, read aloud', () => {
  it('says whose account it uses once, in a few words', () => {
    const { container } = render(<ResourceChip kind="connection" name="Keboola" actsAs="Dana" />)
    const chip = container.querySelector('.resource-chip')!
    expect(chip.querySelector('.resource-chip__as')).toHaveAttribute('aria-hidden', 'true')
    expect(chip.querySelector('.tw\\:sr-only')).toHaveTextContent(/^, uses Dana’s account$/)
    expect(chip).not.toHaveAttribute('tabindex')
    expect(chip).not.toHaveTextContent('anything you change')
  })
})

describe('ResourceChip glyphs', () => {
  it('draws a recipe as a recipe', () => {
    const { container } = render(<ResourceChip kind="recipe" name="Quarter close" />)
    expect(container.querySelector('.resource-chip')).toHaveAttribute('data-kind', 'recipe')
  })
})

describe('ResourceChip groups', () => {
  it('draws a group of people with the people glyph in a neutral colour', () => {
    const { container } = render(<ResourceChip kind="group" name="Finance" />)
    const chip = container.querySelector('.resource-chip')
    expect(chip).toHaveAttribute('data-kind', 'group')
    expect(screen.getByText('Finance')).toBeInTheDocument()
    expect(container.querySelector<HTMLElement>('.resource-chip__glyph')?.style.color).toBe(
      'var(--ds-text-secondary)',
    )
  })
})

describe('ResourceChip kind colour', () => {
  it("draws the glyph in the kind's icon colour, falling back to its ink", () => {
    const { container } = render(<ResourceChip kind="data" name="Finance ledger" />)
    expect(container.querySelector<HTMLElement>('.resource-chip__glyph')?.style.color).toBe(
      'var(--ds-kind-data-mark, var(--ds-kind-data))',
    )
  })
})

describe('ResourceChip neutral', () => {
  it('drops the kind colour from a healthy chip and keeps the problem mark on a broken one', () => {
    const { container } = render(
      <>
        <ResourceChip kind="data" name="Finance ledger" neutral />
        <ResourceChip
          kind="connection"
          name="Keboola"
          neutral
          state="broken"
          stateLabel="Your sign-in expired: reconnect it"
        />
      </>,
    )
    const glyphs = container.querySelectorAll<HTMLElement>('.resource-chip__glyph')
    expect(glyphs).toHaveLength(1)
    expect(glyphs[0]?.style.color).toBe('var(--ds-text-muted)')
    expect(screen.getByText(': Your sign-in expired: reconnect it')).toBeInTheDocument()
  })
})

describe('ResourceChip.More', () => {
  it('expands in place and says so', () => {
    const onClick = vi.fn()
    const { rerender } = render(<ResourceChip.More count={4} onClick={onClick} />)
    const button = screen.getByRole('button', { name: '+4 more' })
    expect(button).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(button)
    expect(onClick).toHaveBeenCalledOnce()
    rerender(<ResourceChip.More count={0} onClick={onClick} expanded />)
    expect(screen.getByRole('button', { name: 'Show fewer' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('links to the full list when there is one', () => {
    render(<ResourceChip.More count={12} href="/catalog?package=sales" />)
    expect(screen.getByRole('link', { name: '+12 more' })).toHaveAttribute(
      'href',
      '/catalog?package=sales',
    )
  })
})

describe('ResourceGroup', () => {
  it('names its list of chips by its label', () => {
    render(
      <ResourceGroup label="Connections">
        <ResourceChip kind="connection" name="Keboola" href="/connections/keboola" />
        {null}
        <ResourceChip kind="connection" name="Linear" />
      </ResourceGroup>,
    )
    const list = screen.getByRole('list', { name: 'Connections' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(2)
    expect(within(list).getByRole('link', { name: 'Keboola' })).toBeInTheDocument()
  })
})

describe('ResourceChip click and title', () => {
  it('hands a click on its own link to onClick and carries a title', () => {
    const onClick = vi.fn()
    render(
      <ResourceChip
        kind="table"
        name="orders"
        href="/catalog/t/orders"
        title="orders · Table"
        onClick={onClick}
      />,
    )
    const link = screen.getByRole('link', { name: 'orders' })
    expect(link).toHaveAttribute('title', 'orders · Table')
    fireEvent.click(link)
    expect(onClick).toHaveBeenCalledTimes(1)
  })

  it('leaves a click on a fix link alone', () => {
    const onClick = vi.fn()
    render(
      <ResourceChip
        kind="connection"
        name="Keboola"
        href="/connections/kbc"
        state="broken"
        fixHref="/me/connections"
        onClick={onClick}
      />,
    )
    fireEvent.click(screen.getByRole('link', { name: 'Keboola' }))
    expect(onClick).not.toHaveBeenCalled()
  })
})
