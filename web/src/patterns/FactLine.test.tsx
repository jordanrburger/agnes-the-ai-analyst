import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { FactLine } from './FactLine'

describe('FactLine', () => {
  it('moves focus to the heading of the section a fact points at', async () => {
    Element.prototype.scrollIntoView = () => undefined
    render(
      <>
        <FactLine
          label="Today in one line"
          facts={[{ id: 'n', text: '3 things need you', href: '#needs' }]}
        />
        <section id="needs">
          <h2>Needs you</h2>
        </section>
      </>,
    )
    expect(screen.getByText('Today in one line:', { exact: false })).toHaveClass('tw:sr-only')
    await userEvent.click(screen.getByRole('link', { name: '3 things need you' }))
    expect(screen.getByRole('heading', { name: 'Needs you' })).toHaveFocus()
  })
})
