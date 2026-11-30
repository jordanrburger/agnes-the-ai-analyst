import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { hrefWithRun } from './runPick'
import { RunSwitch, type RunMode } from './RunSwitch'

function renderSwitch(mode: RunMode, onPick: (mode: RunMode) => void) {
  render(
    <RunSwitch
      mode={mode}
      run={undefined}
      textHref="/workflows/wf-1?tab=runs&run=r1"
      heldId="held"
      held={false}
      onPick={onPick}
    />,
  )
}

describe('RunSwitch', () => {
  it('picks Run from Design and Design from Run', () => {
    const onPick = vi.fn()
    renderSwitch('design', onPick)
    fireEvent.click(screen.getByRole('radio', { name: 'Run' }))
    expect(onPick).toHaveBeenCalledWith('run')
    expect(screen.queryByText('Read the run as text')).toBeNull()
  })

  it('offers the run as text while Run is picked', () => {
    const onPick = vi.fn()
    renderSwitch('run', onPick)
    fireEvent.click(screen.getByRole('radio', { name: 'Design' }))
    expect(onPick).toHaveBeenCalledWith('design')
    expect(screen.getByText('Read the run as text')).toBeTruthy()
  })
})

describe('RunSwitch with a run', () => {
  it('names the run, its version and the way to another run', () => {
    const run = {
      id: 'r1',
      mode: 'test',
      state: 'succeeded',
      created_at: '2026-11-29T20:57:00Z',
      definition_version: 1,
    } as never
    render(
      <RunSwitch
        mode="run"
        run={run}
        runs={[run]}
        runHref={(id) => `/w?run=${id}`}
        runsHref="/w?tab=runs"
        designVersion={2}
        textHref="/w?tab=runs&run=r1"
        heldId="held"
        held={false}
        onPick={() => {}}
      />,
    )
    expect(screen.getByText('Test run')).toBeTruthy()
    expect(screen.getByText(/version 1$/)).toBeTruthy()
    expect(screen.getByText(/This run used version 1/)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'All runs' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Change run' })).toBeTruthy()
  })
})

describe('hrefWithRun', () => {
  it('sets and clears ?run and keeps the other parameters', () => {
    expect(hrefWithRun('/workflows/w', 'tab=diagram', 'r1')).toBe('/workflows/w?tab=diagram&run=r1')
    expect(hrefWithRun('/workflows/w', 'tab=diagram&run=r1', null)).toBe('/workflows/w?tab=diagram')
    expect(hrefWithRun('/workflows/w', 'run=r1', null)).toBe('/workflows/w')
  })
})
