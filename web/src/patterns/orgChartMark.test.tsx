import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { OrgChartMark } from './orgChartMark'

describe('OrgChartMark', () => {
  it('draws no image where there is no photo', () => {
    const { container } = render(<OrgChartMark avatar={<span>AB</span>} />)
    expect(container.querySelector('img')).toBeNull()
    expect(screen.getByText('AB')).toBeTruthy()
  })

  it('keeps the initials under the image until it loads, and after it fails', () => {
    const { container } = render(<OrgChartMark avatar={<span>AB</span>} photoUrl="/p.jpg" />)
    const img = container.querySelector('img') as HTMLImageElement
    expect(screen.getByText('AB')).toBeTruthy()
    expect(img.hasAttribute('data-loaded')).toBe(false)
    fireEvent.load(img)
    expect(img.hasAttribute('data-loaded')).toBe(true)
    fireEvent.error(img)
    expect(container.querySelector('img')).toBeNull()
    expect(screen.getByText('AB')).toBeTruthy()
  })
})
