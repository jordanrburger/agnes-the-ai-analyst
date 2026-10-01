import { render, screen, within } from '@testing-library/react'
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
})
