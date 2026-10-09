import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { SectionCard } from './SectionCard'

describe('SectionCard', () => {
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
