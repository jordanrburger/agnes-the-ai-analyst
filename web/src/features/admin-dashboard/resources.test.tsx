import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { ServerResources } from './api'
import { ResourcesBody } from './resources'

function resources(freeRatio: number, status: ServerResources['disk']['status']): ServerResources {
  const total = 100 * 1024 ** 3
  return {
    disk: {
      status,
      state: null,
      data: {
        path: '/data',
        total_bytes: total,
        used_bytes: Math.round(total * (1 - freeRatio)),
        free_bytes: Math.round(total * freeRatio),
        free_ratio: freeRatio,
      },
    },
    extracts: {
      total_bytes: 3 * 1024 ** 3,
      sources: [{ source: 'keboola', bytes: 3 * 1024 ** 3, files: 40 }],
    },
    memory: {
      total_bytes: 16 * 1024 ** 3,
      available_bytes: 8 * 1024 ** 3,
      limit_bytes: null,
      used_bytes: null,
    },
    cpu: { logical_count: 4, quota_cores: null, load_1m: 0.5, load_5m: 0.4, load_15m: 0.3 },
  }
}

describe('ResourcesBody', () => {
  it('shows disk, extracts, memory and CPU without a warning while the disk is healthy', () => {
    render(<ResourcesBody resources={resources(0.5, 'ok')} />)
    expect(screen.getByText('Synced extracts')).toBeInTheDocument()
    expect(screen.getByText('keboola 3 GB')).toBeInTheDocument()
    expect(screen.getByText('4 cores')).toBeInTheDocument()
    expect(screen.getByText('of 16 GB on this machine')).toBeInTheDocument()
    expect(screen.getByText('Load 0.5 now, 0.4 over 5 min, 0.3 over 15 min')).toBeInTheDocument()
    expect(screen.queryByText(/grow the data disk/)).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Open tables' })).not.toBeInTheDocument()
  })

  it('warns when the disk guard grades the disk as warning and says what to do', () => {
    render(<ResourcesBody resources={resources(0.08, 'warning')} />)
    expect(screen.getByText('Data disk is running low')).toBeInTheDocument()
    expect(screen.getByText(/ask whoever runs Agnes to grow the data disk/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open tables' })).toHaveAttribute(
      'href',
      '/admin/tables',
    )
  })

  it('goes red when the disk guard grades the disk as error', () => {
    render(<ResourcesBody resources={resources(0.03, 'error')} />)
    expect(screen.getByText('Data disk is almost full')).toBeInTheDocument()
    expect(screen.getByText(/3 GB is free/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open tables' })).toHaveAttribute(
      'href',
      '/admin/tables',
    )
  })
})
