import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { GroupsControls } from './GroupsControls'
import { EMPTY_VISIT, nextVisit, type GroupsLayer, type LayerVisit } from './useGroupsLayer'

const slotsOf = (visit: LayerVisit) => Object.fromEntries(visit.slots)

describe('colour slots within a visit', () => {
  it('keeps a slot while its group stays on and gives an old slot back while it is free', () => {
    const first = nextVisit(EMPTY_VISIT, ['a', 'b', 'c'])
    expect(slotsOf(first)).toEqual({ a: 0, b: 1, c: 2 })
    const off = nextVisit(first, ['b', 'c'])
    expect(slotsOf(off)).toEqual({ b: 1, c: 2 })
    expect(off.seen).toEqual(['a', 'b', 'c'])
    expect(slotsOf(nextVisit(off, ['b', 'c', 'a']))).toEqual({ a: 0, b: 1, c: 2 })
    const taken = nextVisit(nextVisit(off, ['b', 'c', 'd']), ['b', 'c', 'd', 'a'])
    expect(slotsOf(taken)).toEqual({ b: 1, c: 2, d: 0, a: 3 })
  })
})

function layerWithAllOff(): GroupsLayer {
  return {
    active: true,
    own: true,
    deciding: false,
    groups: [
      {
        id: 'g1',
        label: 'Platform guild',
        origin: undefined,
        memberCount: 2,
        listed: 2,
        loadedCount: 2,
        truncated: false,
        on: false,
        slot: undefined,
        colour: undefined,
        members: new Set(),
        loading: false,
        failed: false,
        gone: false,
        retry: () => undefined,
      },
    ],
    coloured: [],
    membership: new Map(),
    rows: [],
    loading: false,
    failed: false,
    error: undefined,
    truncated: false,
    full: false,
    toggle: vi.fn(),
    add: vi.fn(),
    retry: vi.fn(),
  }
}

describe('the groups in Display', () => {
  it('keeps a group that was turned off as a row the reader can turn back on', () => {
    const layer = layerWithAllOff()
    render(
      <QueryClientProvider client={new QueryClient()}>
        <GroupsControls layer={layer} />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Choose groups' }))
    const row = screen.getByRole('switch', { name: /^Platform guild/ })
    expect(row).not.toBeChecked()
    expect(screen.queryByText(/You are in no groups yet/)).toBeNull()
    row.click()
    expect(layer.toggle).toHaveBeenCalledWith('g1', true)
  })
})
