import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AccessBody } from './AccessBody'

const parts = {
  editor: <p>sharing editor</p>,
  classic: <p>classic access</p>,
  transfer: <p>transfer control</p>,
}

describe('AccessBody', () => {
  it('renders only the inline sharing editor when inline sharing is on', () => {
    render(<AccessBody inlineSharing {...parts} />)
    expect(screen.getByText('sharing editor')).toBeVisible()
    expect(screen.queryByText('classic access')).toBeNull()
    expect(screen.getByText('transfer control')).toBeVisible()
  })

  it('renders only the classic access section otherwise', () => {
    render(<AccessBody inlineSharing={false} {...parts} />)
    expect(screen.getByText('classic access')).toBeVisible()
    expect(screen.queryByText('sharing editor')).toBeNull()
    expect(screen.queryByText(/inlineSharing/)).toBeNull()
  })
})
