import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { TreePicker, type TreeNode } from './TreePicker'

const SITE: TreeNode = { id: 'site', name: 'Finance', branch: true, selectable: false }
const BUDGET: TreeNode = { id: 'budget', name: 'Budget', branch: true }

const load = (trail: readonly TreeNode[]) =>
  Promise.resolve(trail.length === 0 ? [SITE] : trail.length === 1 ? [BUDGET] : [])

const noun = { one: 'folder', other: 'folders' }

describe('TreePicker', () => {
  it('drills into a branch, ticks a node with its path and walks back by the breadcrumb', async () => {
    const onToggle = vi.fn()
    render(
      <TreePicker
        label="Folders"
        rootLabel="All sites"
        noun={noun}
        load={load}
        selected={new Set()}
        onToggle={onToggle}
      />,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Open Finance' }))
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select Finance / Budget' }))
    expect(onToggle).toHaveBeenCalledWith(
      expect.objectContaining({ path: 'Finance / Budget' }),
      true,
    )
    fireEvent.click(screen.getByRole('button', { name: 'All sites' }))
    expect(await screen.findByRole('button', { name: 'Open Finance' })).toBeTruthy()
  })

  it('shows a refused tick on its row', async () => {
    render(
      <TreePicker
        label="Folders"
        rootLabel="All sites"
        noun={noun}
        load={() => Promise.resolve([BUDGET])}
        selected={new Set()}
        onToggle={() => Promise.reject(new Error('Not allowed to sync this folder.'))}
      />,
    )
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select Budget' }))
    expect((await screen.findByRole('alert')).textContent).toBe('Not allowed to sync this folder.')
  })

  it('runs a server search past the minimum length and shows its notice', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const run = vi.fn(() =>
      Promise.resolve({
        matches: [{ node: BUDGET, path: 'Finance / Budget' }],
        notice: 'Stopped after 200 folders visited.',
      }),
    )
    render(
      <TreePicker
        label="Folders"
        rootLabel="All sites"
        noun={noun}
        load={load}
        search={{ modes: [{ value: 'prefix', label: 'Starts with' }], run }}
        selected={new Set()}
        onToggle={() => undefined}
      />,
    )
    const box = await screen.findByRole('searchbox', { name: 'Search folders' })
    fireEvent.change(box, { target: { value: 'b' } })
    await act(() => vi.advanceTimersByTimeAsync(400))
    expect(run).not.toHaveBeenCalled()
    fireEvent.change(box, { target: { value: 'bu' } })
    await act(() => vi.advanceTimersByTimeAsync(400))
    expect(run).toHaveBeenCalledWith('bu', 'prefix', [])
    expect(await screen.findByText('Stopped after 200 folders visited.')).toBeTruthy()
    expect(screen.getByRole('checkbox', { name: 'Select Finance / Budget' })).toBeTruthy()
    vi.useRealTimers()
  })
})
