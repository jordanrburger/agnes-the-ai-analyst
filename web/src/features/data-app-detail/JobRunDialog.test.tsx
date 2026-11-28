import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { JobRunDialog } from './JobRunDialog'
import type { DataAppJob } from './types'

const JOB = {
  name: 'sync',
  params: {
    type: 'object',
    properties: {
      dry_run: { type: 'boolean', description: 'Report only.' },
      rows: { type: 'integer' },
      tables: { type: 'array', items: { type: 'string' } },
    },
    required: ['rows'],
  },
} as unknown as DataAppJob

describe('JobRunDialog', () => {
  it('sends the params typed as the job declares them, and waits for the required ones', async () => {
    const onRun = vi.fn()
    render(<JobRunDialog job={JOB} busy={false} onRun={onRun} onClose={() => {}} />)
    const run = screen.getByRole('button', { name: 'Run' })
    await userEvent.click(run)
    expect(onRun).not.toHaveBeenCalled()
    await userEvent.type(screen.getByRole('textbox', { name: 'Rows' }), '42')
    await userEvent.type(screen.getByRole('textbox', { name: 'Tables' }), 'a{enter}b')
    await userEvent.click(screen.getByRole('button', { name: 'Run' }))
    expect(onRun).toHaveBeenCalledWith({ rows: 42, tables: ['a', 'b'] })
  })
})
