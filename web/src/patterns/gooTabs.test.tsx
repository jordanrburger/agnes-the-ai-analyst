import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

const GOO_TABS = readFileSync(
  join(__dirname, '..', '..', '..', 'app', 'web', 'static', 'js', 'goo_tabs.js'),
  'utf8',
)

const strip = () =>
  '<div role="tablist"><button role="tab" aria-selected="true">A</button><button role="tab">B</button></div>'
const layers = () => document.querySelectorAll('.goo-tabs__layer').length

afterEach(() => {
  document.body.innerHTML = ''
  delete document.documentElement.dataset.look
})

describe('goo tabs', () => {
  it('leaves the classic look alone and dresses strips only in the next look', async () => {
    document.body.innerHTML = strip()
    new Function(GOO_TABS)()
    expect(layers()).toBe(0)
    document.documentElement.dataset.look = 'next'
    await waitFor(() => expect(layers()).toBe(1))
  })

  it('dresses a strip added later and undresses everything on the way back to classic', async () => {
    document.documentElement.dataset.look = 'next'
    new Function(GOO_TABS)()
    document.body.insertAdjacentHTML('beforeend', strip())
    await waitFor(() => expect(layers()).toBe(1))
    document.documentElement.dataset.look = 'classic'
    await waitFor(() => expect(layers()).toBe(0))
    expect(document.querySelector('[data-goo-tabs]')).toBeNull()
  })
})
