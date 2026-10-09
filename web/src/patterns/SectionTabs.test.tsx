import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SectionTabs } from './SectionTabs'

describe('SectionTabs', () => {
  it('shows a count next to a tab label, and none at zero', () => {
    render(
      <SectionTabs
        items={[
          { label: 'Requests', href: '/r', active: true, count: 7 },
          { label: 'Empty', href: '/e', active: false, count: 0 },
        ]}
      />,
    )
    expect(screen.getByRole('tab', { name: 'Requests 7' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Empty' })).toBeInTheDocument()
  })
})
