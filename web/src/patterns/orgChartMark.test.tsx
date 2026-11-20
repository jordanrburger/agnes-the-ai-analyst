import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { OrgChartMark } from './orgChartMark'

describe('OrgChartMark', () => {
  it('shows the avatar where there is no photo', () => {
    render(<OrgChartMark avatar={<span>AB</span>} />)
    expect(screen.getByText('AB')).toBeTruthy()
  })

  it('keeps the avatar when the photo fails to load', () => {
    const { container } = render(<OrgChartMark avatar={<span>AB</span>} photoUrl="/p.jpg" />)
    fireEvent.error(container.querySelector('img') as HTMLImageElement)
    expect(screen.getByText('AB')).toBeTruthy()
  })
})
