import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { HOME_SHAPE_KEY, HOME_SHAPE_SCRIPT, HOME_SIZES_KEY } from '../../patterns/homeShape'
import { PageSkeleton } from '../../patterns/PageSkeleton'
import { lastHomeShape } from './lastShape'

const classic = () =>
  renderToStaticMarkup(createElement(PageSkeleton, { kind: 'home', classic: true }))

const firstPaint = () => {
  const host = document.createElement('div')
  const script = document.createElement('script')
  host.append(script)
  new Function('document', HOME_SHAPE_SCRIPT)({
    currentScript: script,
    getElementById: (id: string) => document.getElementById(id),
  })
  const { shape, tiles, lead, cells } = host.dataset
  return { shape, tiles, lead, cells, px: host.style.getPropertyValue('--home-lead') }
}

const remember = (shape: object) =>
  window.localStorage.setItem(HOME_SHAPE_KEY, JSON.stringify(shape))

describe('Home remembers how it ended last visit', () => {
  beforeEach(() => {
    const bootstrap = document.createElement('script')
    bootstrap.id = 'agnes-bootstrap'
    bootstrap.type = 'application/json'
    bootstrap.textContent = JSON.stringify({ user: { id: 7 } })
    document.body.append(bootstrap)
  })
  afterEach(() => {
    window.localStorage.clear()
    document.getElementById('agnes-bootstrap')?.remove()
  })

  it('opens on Start here at the size it had, in React and before the bundle alike', () => {
    expect(lastHomeShape('7')).toBeUndefined()
    expect(classic()).not.toContain('data-shape')
    expect(firstPaint().shape).toBeUndefined()
    remember({
      kind: 'start',
      lead: ['numbers'],
      steps: ['ask', 'agent'],
      user: '7',
      leadPx: 180,
      leadAt: Math.round(window.innerWidth / 160),
    })
    window.localStorage.setItem(HOME_SIZES_KEY, JSON.stringify({ 'numbers:cells': 2 }))
    expect(lastHomeShape('7')).toEqual({
      kind: 'start',
      lead: ['numbers'],
      steps: ['ask', 'agent'],
    })
    expect(classic()).toMatch(
      /data-shape="start" data-tiles="2" data-lead="numbers" data-cells="2" style="--home-lead:180px"/,
    )
    expect(firstPaint()).toMatchObject({
      shape: 'start',
      tiles: '2',
      lead: 'numbers',
      cells: '2',
      px: '180px',
    })
  })

  it('keeps the sections for someone else on the same browser and for anything it cannot read', () => {
    remember({ kind: 'start', lead: [], steps: ['ask'], user: '8' })
    expect(lastHomeShape('7')).toBeUndefined()
    expect(classic()).not.toContain('data-shape')
    expect(firstPaint().shape).toBeUndefined()
    remember({ kind: 'start', lead: [], steps: [], user: '7' })
    expect(classic()).not.toContain('data-shape')
    expect(firstPaint().shape).toBeUndefined()
    remember({ kind: 'sections', user: '7' })
    expect(lastHomeShape('7')).toEqual({ kind: 'sections' })
    expect(classic()).not.toContain('data-shape')
    window.localStorage.setItem(HOME_SHAPE_KEY, 'not json')
    expect(lastHomeShape('7')).toBeUndefined()
    expect(firstPaint().shape).toBeUndefined()
  })
})
