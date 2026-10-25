import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { FontPicker } from './FontPicker'

function picker() {
  const onPick = vi.fn()
  render(
    <>
      <span id="heading-font">Heading font</span>
      <FontPicker labelledBy="heading-font" value="default" designFamily={null} onPick={onPick} />
    </>,
  )
  return { onPick, box: screen.getByRole('combobox', { name: 'Heading font' }) }
}

describe('FontPicker', () => {
  it('finds a family by a lowercase name', async () => {
    const user = userEvent.setup()
    const { onPick, box } = picker()
    await user.click(box)
    await user.keyboard('{Control>}a{/Control}')
    await user.keyboard('lora')
    await user.click(await screen.findByRole('option', { name: 'Lora' }))
    expect(onPick).toHaveBeenCalledWith('lora')
  })

  it('finds a family by the start of its name', async () => {
    const user = userEvent.setup()
    const { box } = picker()
    await user.click(box)
    await user.keyboard('{Control>}a{/Control}')
    await user.keyboard('playfair')
    expect(await screen.findByRole('option', { name: 'Playfair Display' })).toBeInTheDocument()
  })

  it('says so when nothing matches', async () => {
    const user = userEvent.setup()
    const { box } = picker()
    await user.click(box)
    await user.keyboard('{Control>}a{/Control}')
    await user.keyboard('zzz')
    expect(await screen.findByText('No font matches')).toBeInTheDocument()
  })
})
