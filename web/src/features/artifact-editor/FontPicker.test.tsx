import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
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

afterEach(() => {
  vi.unstubAllGlobals()
  Reflect.deleteProperty(document, 'fonts')
})

describe('FontPicker', () => {
  it('loads each listed face once, on the first open, and keeps searching by name', async () => {
    const requested: string[] = []
    class FakeFace {
      constructor(
        readonly family: string,
        readonly source: string,
      ) {}
      load() {
        requested.push(this.source)
        return Promise.resolve(this)
      }
    }
    vi.stubGlobal('FontFace', FakeFace)
    Object.defineProperty(document, 'fonts', {
      value: { add: vi.fn(), ready: Promise.resolve() },
      configurable: true,
    })
    const user = userEvent.setup()
    const { box } = picker()
    expect(requested).toHaveLength(0)
    await user.click(box)
    const first = requested.length
    expect(first).toBeGreaterThan(10)
    expect(new Set(requested).size).toBe(first)
    expect(requested.every((source) => source.includes('latin.woff2'))).toBe(true)
    await user.keyboard('{Escape}')
    await user.click(box)
    expect(requested).toHaveLength(first)
    await user.keyboard('lora')
    expect(await screen.findByRole('option', { name: 'Lora' })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: 'Playfair Display' })).toBeNull()
  })

  it('finds a family by a lowercase name', async () => {
    const user = userEvent.setup()
    const { onPick, box } = picker()
    await user.click(box)
    await user.keyboard('lora')
    await user.click(await screen.findByRole('option', { name: 'Lora' }))
    expect(onPick).toHaveBeenCalledWith('lora')
  })

  it('finds a family by the start of its name', async () => {
    const user = userEvent.setup()
    const { box } = picker()
    await user.click(box)
    await user.keyboard('playfair')
    expect(await screen.findByRole('option', { name: 'Playfair Display' })).toBeInTheDocument()
  })

  it('selects the name on the click that focuses the picker, not on the next click', async () => {
    const user = userEvent.setup()
    const { box } = picker()
    const input = box as HTMLInputElement
    await user.click(box)
    expect([input.selectionStart, input.selectionEnd]).toEqual([0, input.value.length])
    await user.click(box)
    expect(input.selectionStart).toBe(input.selectionEnd)
  })

  it('says so when nothing matches', async () => {
    const user = userEvent.setup()
    const { box } = picker()
    await user.click(box)
    await user.keyboard('zzz')
    expect(await screen.findByText('No font matches')).toBeInTheDocument()
  })
})
