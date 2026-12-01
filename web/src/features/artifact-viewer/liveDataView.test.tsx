import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { DataStatus } from './liveData'
import { DataMark } from './liveDataView'

function status(mode: 'shared' | 'viewer'): DataStatus {
  return {
    mode,
    version: 1,
    reader: 'self',
    frame: { state: 'unknown', reason: null },
    refreshed_at: '2026-12-01T10:00:00+00:00',
    withheld: ['revenue'],
  } as DataStatus
}

describe('DataMark', () => {
  it.each(['shared', 'viewer'] as const)('names the withheld queries in %s mode', async (mode) => {
    render(
      <DataMark
        state={{
          status: status(mode),
          failure: 'none',
          progress: null,
          refresh: 'idle',
          cadenceUntil: null,
        }}
        onRefresh={() => undefined}
        onRetry={() => undefined}
      />,
    )
    await userEvent.click(screen.getByRole('button'))
    expect(await screen.findByText('Numbers not shown for revenue.')).toBeTruthy()
  })
})
