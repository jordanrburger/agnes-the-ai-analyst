import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { FeatureOff } from './FeatureOff'

describe('FeatureOff', () => {
  it('offers an action only when there is somewhere to go', () => {
    const { rerender } = render(<FeatureOff name="Decisions" what="" settingHref="/s" />)
    expect(screen.getByRole('link')).toHaveAttribute('href', '/s')
    rerender(<FeatureOff name="Decisions" what="" />)
    expect(screen.queryByRole('link')).toBeNull()
  })
})
