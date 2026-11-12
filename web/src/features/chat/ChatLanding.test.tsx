import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ChatLanding } from './ChatLanding'
import type { LandingView } from './useLanding'

const VIEW: LandingView = {
  greeting: { text: 'Good morning, Dana', night: false },
  description: 'Answers from your data.',
  reach: { kind: 'none' },
  composerNote: null,
  skills: { names: [], more: 0 },
  trust: null,
  setup: null,
  lede: null,
  offerTools: false,
  starters: null,
  loading: false,
  failed: false,
  placeholder: null,
}

const MARK = 'data:image/svg+xml;base64,PHN2Zy8+'

const mount = (brandMark: string | null) =>
  render(
    <ChatLanding
      view={VIEW}
      brand="Acme"
      branded
      brandMark={brandMark}
      agentId={null}
      picker={null}
      composer={null}
      starters={null}
    />,
  )

describe('chat landing hero on a branded instance', () => {
  it('shows the instance logo mark, and the monogram only when no mark is set', () => {
    const { container, unmount } = mount(MARK)
    expect(container.querySelector('[data-logo="image"] img')).toHaveAttribute('src', MARK)
    unmount()
    expect(mount(null).container.querySelector('[data-logo="monogram"]')).toHaveTextContent('AC')
  })
})

describe('chat landing while the instance is being set up', () => {
  it('makes the setup heading the page title', () => {
    render(
      <ChatLanding
        view={{
          ...VIEW,
          setup: {
            heading: 'Set up Agnes for your team',
            lede: 'Nothing is connected yet.',
            action: { label: 'Add your first data', href: '/admin/data-sources' },
          },
        }}
        brand="Acme"
        branded={false}
        brandMark={null}
        agentId={null}
        picker={null}
        composer={null}
        starters={null}
      />,
    )
    expect(
      screen.getByRole('heading', { level: 1, name: 'Set up Agnes for your team' }),
    ).toBeInTheDocument()
  })
})
