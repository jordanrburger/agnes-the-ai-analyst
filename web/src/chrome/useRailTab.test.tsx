import { afterEach, describe, expect, it } from 'vitest'
import { fullyVisibleWithin } from './useRailTab'

function rect(top: number, height: number): DOMRect {
  return {
    top,
    bottom: top + height,
    height,
    left: 0,
    right: 200,
    width: 200,
    x: 0,
    y: top,
    toJSON: () => ({}),
  }
}

afterEach(() => {
  document.body.innerHTML = ''
})

function build(itemTop: number, padding = '') {
  const rail = document.createElement('nav')
  const area = document.createElement('div')
  area.style.overflowY = 'auto'
  if (padding) area.style.scrollPaddingTop = padding
  const item = document.createElement('a')
  area.append(item)
  rail.append(area)
  document.body.append(rail)
  area.getBoundingClientRect = () => rect(100, 200)
  item.getBoundingClientRect = () => rect(itemTop, 32)
  return { rail, item }
}

describe('fullyVisibleWithin', () => {
  it('accepts a row inside its scrolling area', () => {
    const { rail, item } = build(150)
    expect(fullyVisibleWithin(item, rail)).toBe(true)
  })

  it('rejects a row scrolled above or below the area', () => {
    expect(fullyVisibleWithin(build(60).item, document.querySelector('nav')!)).toBe(false)
    document.body.innerHTML = ''
    const below = build(290)
    expect(fullyVisibleWithin(below.item, below.rail)).toBe(false)
  })

  it('treats the sticky label band at the top as hidden', () => {
    const { rail, item } = build(110, '28px')
    expect(fullyVisibleWithin(item, rail)).toBe(false)
  })
})
