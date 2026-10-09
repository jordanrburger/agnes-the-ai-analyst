import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { SectionCard } from './SectionCard'

describe('SectionCard', () => {
  it('renders a titled card with its meta, actions and body', () => {
    render(
      <SectionCard
        id="facts"
        title="Facts"
        meta="Three of them"
        actions={<button type="button">Edit</button>}
      >
        <p>Body</p>
      </SectionCard>,
    )
    const card = document.getElementById('facts')
    expect(card).toHaveClass('pattern-section')
    expect(screen.getByRole('heading', { level: 3, name: 'Facts' })).toBeInTheDocument()
    expect(screen.getByText('Three of them')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit' })).toBeInTheDocument()
    expect(screen.getByText('Body')).toBeInTheDocument()
  })

  it('places badges on the title row, beside the heading', () => {
    render(
      <SectionCard id="review" title="Review" badges={<span>high</span>} meta="Subtitle">
        <p>Body</p>
      </SectionCard>,
    )
    const heading = screen.getByRole('heading', { level: 3, name: 'Review' })
    const row = heading.parentElement as HTMLElement
    expect(row).toHaveClass('pattern-section__title-row')
    expect(within(row).getByText('high')).toBeInTheDocument()
    expect(within(row).queryByText('Subtitle')).not.toBeInTheDocument()
  })

  it('keeps the bare heading when no badges are given', () => {
    render(
      <SectionCard id="plain" title="Plain">
        <p>Body</p>
      </SectionCard>,
    )
    expect(document.querySelector('#plain .pattern-section__title-row')).toBeNull()
  })

  it('marks a danger card through its tone', () => {
    render(
      <SectionCard id="danger" title="Danger zone" tone="danger">
        <p>Delete</p>
      </SectionCard>,
    )
    expect(document.getElementById('danger')).toHaveAttribute('data-tone', 'danger')
  })

  it('starts a closed collapsible section folded and opens it from the title', async () => {
    render(
      <SectionCard id="advanced" title="Advanced" collapsible="closed">
        <p>Body</p>
      </SectionCard>,
    )
    const toggle = screen.getByRole('button', { name: 'Advanced' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByText('Body')).not.toBeVisible()
    await userEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('Body')).toBeVisible()
  })

  it('keeps unsaved input while a collapsible section is folded', async () => {
    render(
      <SectionCard id="advanced" title="Advanced" collapsible="open">
        <input aria-label="Name" />
      </SectionCard>,
    )
    await userEvent.type(screen.getByRole('textbox', { name: 'Name' }), 'draft')
    const toggle = screen.getByRole('button', { name: 'Advanced' })
    await userEvent.click(toggle)
    expect(screen.queryByRole('textbox', { name: 'Name' })).not.toBeInTheDocument()
    await userEvent.click(toggle)
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('draft')
  })

  it('starts an open collapsible section unfolded', () => {
    render(
      <SectionCard id="advanced" title="Advanced" collapsible="open">
        <p>Body</p>
      </SectionCard>,
    )
    expect(screen.getByRole('button', { name: 'Advanced' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    expect(screen.getByText('Body')).toBeInTheDocument()
  })
})

describe('SectionCard without a divider', () => {
  it('marks the card so its header drops the band', () => {
    render(
      <SectionCard id="about" title="About" divider={false}>
        <p>Body</p>
      </SectionCard>,
    )
    expect(document.getElementById('about')).toHaveAttribute('data-divider', 'false')
  })

  it('keeps the collapsible state on the wrapper the closed-header padding keys off', () => {
    render(
      <SectionCard id="adv" title="Advanced" collapsible="closed" divider={false}>
        <p>Body</p>
      </SectionCard>,
    )
    const card = document.getElementById('adv') as HTMLElement
    expect(card.querySelector('.pattern-section__collapsible')).toHaveAttribute(
      'data-state',
      'closed',
    )
  })
})
