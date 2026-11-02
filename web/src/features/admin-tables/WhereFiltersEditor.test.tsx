import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { WhereFiltersEditor } from './WhereFiltersEditor'

function Harness({ initial = '' }: { initial?: string }) {
  const [value, setValue] = useState(initial)
  return (
    <>
      <WhereFiltersEditor label="Row filter" value={value} onChange={setValue} />
      <output aria-label="json">{value}</output>
    </>
  )
}

describe('WhereFiltersEditor', () => {
  it('builds the filter JSON from a row instead of hand-written JSON', async () => {
    render(<Harness />)
    await userEvent.click(screen.getByRole('button', { name: 'Add filter' }))
    await userEvent.type(screen.getByRole('textbox', { name: 'Column for new filter' }), 'country')
    await userEvent.type(screen.getByRole('textbox', { name: 'Values for new filter' }), 'CZ, SK')
    expect(JSON.parse(screen.getByLabelText('json').textContent ?? '')).toEqual([
      { column: 'country', operator: 'eq', values: ['CZ', 'SK'] },
    ])
  })

  it('opens stored filters as rows and keeps raw JSON one click away', async () => {
    render(<Harness initial='[{"column":"region","operator":"ne","values":["EU"]}]' />)
    expect(screen.getByRole('textbox', { name: 'Column for region' })).toHaveValue('region')
    await userEvent.click(screen.getByRole('button', { name: 'Edit raw JSON' }))
    expect(screen.getByRole('textbox', { name: 'Row filter' })).toHaveValue(
      '[{"column":"region","operator":"ne","values":["EU"]}]',
    )
  })

  it('leaves saved filters untouched until the admin edits them', () => {
    const saved = '[\n  {"column": "region", "operator": "ne", "values": ["EU"]}\n]'
    render(<Harness initial={saved} />)
    expect(screen.getByLabelText('json').textContent).toBe(saved)
  })
})
