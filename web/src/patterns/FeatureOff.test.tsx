import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { FeatureOff } from './FeatureOff'

const what = 'One log of the decisions your company made.'

describe('FeatureOff', () => {
  it('gives an admin the switch itself', () => {
    render(
      <FeatureOff name="Decisions" what={what} settingHref="/admin/server-config/knowledge#x" />,
    )
    expect(screen.getByText('Decisions isn’t turned on here')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Turn on' })).toHaveAttribute(
      'href',
      '/admin/server-config/knowledge#x',
    )
  })

  it('points a member at the people who can help, or says who can', () => {
    const { rerender } = render(<FeatureOff name="Decisions" what={what} askHref="/support" />)
    expect(screen.getByRole('link', { name: 'Ask an admin' })).toHaveAttribute('href', '/support')
    rerender(<FeatureOff name="Decisions" what={what} />)
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getByText(/An admin can turn it on in Server settings/)).toBeInTheDocument()
  })
})
