import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { ChoiceList } from './ChoiceList'

const ITEMS = [
  { value: 'a', title: 'Alpha', description: 'First one' },
  { value: 'b', title: 'Beta', description: 'Second one' },
  { value: 'c', title: 'Gamma', description: 'Third one' },
] as const

function Harness() {
  const [value, setValue] = useState<'a' | 'b' | 'c'>('a')
  return <ChoiceList label="Letters" items={ITEMS} value={value} onChange={setValue} />
}

describe('ChoiceList', () => {
  it('is a radio group that opens only the chosen item', () => {
    render(<Harness />)
    const group = screen.getByRole('radiogroup', { name: 'Letters' })
    const radios = screen.getAllByRole('radio')
    expect(group).toBeTruthy()
    expect(radios[0]).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText('First one')).toBeTruthy()
    expect(screen.queryByText('Second one')).toBeNull()
    fireEvent.click(radios[1]!)
    expect(radios[1]).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText('Second one')).toBeTruthy()
    expect(screen.queryByText('First one')).toBeNull()
  })

  it('takes one Tab stop and moves the choice with the arrow keys, wrapping round', () => {
    render(<Harness />)
    const radios = screen.getAllByRole('radio')
    expect(radios.map((r) => r.tabIndex)).toEqual([0, -1, -1])
    fireEvent.keyDown(radios[0]!, { key: 'ArrowUp' })
    expect(radios[2]).toHaveAttribute('aria-checked', 'true')
    expect(document.activeElement).toBe(radios[2])
    fireEvent.keyDown(radios[2]!, { key: 'ArrowDown' })
    expect(radios[0]).toHaveAttribute('aria-checked', 'true')
    fireEvent.keyDown(radios[0]!, { key: 'End' })
    expect(radios[2]).toHaveAttribute('aria-checked', 'true')
  })

  it("opens an item's detail under it, outside the radio, only while it is chosen", () => {
    render(
      <ChoiceList
        label="Letters"
        items={[
          { value: 'a', title: 'Alpha', detail: <a href="#a">Alpha link</a> },
          { value: 'b', title: 'Beta', detail: <a href="#b">Beta link</a> },
        ]}
        value="a"
        onChange={() => undefined}
      />,
    )
    const link = screen.getByRole('link', { name: 'Alpha link' })
    expect(link.closest('[role="radio"]')).toBeNull()
    expect(screen.queryByRole('link', { name: 'Beta link' })).toBeNull()
  })
})
