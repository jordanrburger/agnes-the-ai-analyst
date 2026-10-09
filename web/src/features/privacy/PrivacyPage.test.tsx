import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { PrivacyPage } from './PrivacyPage'

describe('PrivacyPage', () => {
  it('names the operating organization and links the support contact', () => {
    render(
      <PrivacyPage
        instance={{
          name: 'Acme',
          brand: 'Agnes',
          support: [
            { text: 'Write to ', href: null },
            { text: 'help', href: 'mailto:help@example.com' },
          ],
        }}
      />,
    )
    expect(screen.getByText('Acme')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'help' })).toHaveAttribute(
      'href',
      'mailto:help@example.com',
    )
  })

  it('omits the support contact when none is set', () => {
    render(<PrivacyPage instance={{ name: '', brand: 'Agnes' }} />)
    expect(screen.queryByText(/Support contact/)).not.toBeInTheDocument()
  })
})
