import { describe, expect, it } from 'vitest'
import { backTarget } from './backTarget'

const fallback = { label: 'Artifacts', href: '/artifacts?return=x' }

describe('viewer back target', () => {
  it('goes back to the in-app page the viewer was entered from, named after it', () => {
    const previous = { href: '/artifacts?space=s1', title: 'Board pack — Acme' }
    expect(backTarget(previous, fallback)).toEqual({
      label: 'Back to Board pack',
      href: '/artifacts?space=s1',
      back: true,
    })
  })

  it('links to the fallback when the viewer was opened directly', () => {
    expect(backTarget(null, fallback)).toEqual({
      label: 'Back to Artifacts',
      href: '/artifacts?return=x',
      back: false,
    })
  })
})
