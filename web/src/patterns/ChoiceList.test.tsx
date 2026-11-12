import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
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

  it('keeps a Tab stop when the chosen value is not among the items', () => {
    render(
      <ChoiceList label="Letters" items={ITEMS} value={'z' as 'a'} onChange={() => undefined} />,
    )
    const radios = screen.getAllByRole('radio')
    expect(radios.map((r) => r.tabIndex)).toEqual([0, -1, -1])
    expect(radios.every((r) => r.getAttribute('aria-checked') === 'false')).toBe(true)
  })

  it("lets the chosen item's detail be used without changing the choice", () => {
    const onChange = vi.fn()
    render(
      <ChoiceList
        label="Letters"
        items={[
          { value: 'a', title: 'Alpha', detail: <button type="button">Copy</button> },
          { value: 'b', title: 'Beta', detail: <button type="button">Copy</button> },
        ]}
        value="a"
        onChange={onChange}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(onChange).not.toHaveBeenCalled()
  })

  it('offers a quick filter past six items that ignores case and accents', () => {
    const items = ['Alpha', 'Beta', 'Gamma', 'Delta', 'Epsilon', 'Zeta', 'Zürich'].map((t) => ({
      value: t,
      title: t,
    }))
    render(<ChoiceList label="Places" items={items} value="Alpha" onChange={() => undefined} />)
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search Places' }), {
      target: { value: 'zuri' },
    })
    expect(screen.getAllByRole('radio').map((r) => r.textContent)).toEqual(['Zürich'])
  })
})
