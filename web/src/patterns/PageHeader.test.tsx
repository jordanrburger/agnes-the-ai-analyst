import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { hueFor } from './LogoOrMonogram'
import { PageHeader } from './PageHeader'

describe('PageHeader media and badges', () => {
  it('renders the same markup as before when neither slot is given', () => {
    const { container } = render(
      <PageHeader
        eyebrow="Admin"
        title="Rows"
        subtitle="All rows."
        back={{ href: '/a', label: 'Back' }}
      />,
    )
    const main = container.querySelector('.page-header__main')
    expect([...(main?.children ?? [])].map((el) => el.className)).toEqual([
      'page-header__back',
      'page-header__eyebrow',
      'page-header__title',
      'page-header__subtitle page-header__subtitle--text',
    ])
    expect(container.querySelector('.page-header__media')).toBeNull()
    expect(container.querySelector('.page-header__badges')).toBeNull()
  })

  it('shows a cover image beside the title, hidden from assistive tech', () => {
    const { container } = render(
      <PageHeader title="Revenue" media={{ name: 'Revenue', src: '/cover.png' }} />,
    )
    const media = container.querySelector('.page-header__media')
    expect(media).toHaveAttribute('data-media', 'image')
    expect(media).toHaveAttribute('data-shape', 'cover')
    expect(media).toHaveAttribute('aria-hidden')
    expect(media?.querySelector('img')).toHaveAttribute('src', '/cover.png')
    expect(media?.querySelector('img')).toHaveAttribute('alt', '')
    expect(screen.getByRole('heading', { name: 'Revenue' })).toBeInTheDocument()
  })

  it('falls back to a token-coloured monogram when the cover fails to load', () => {
    const { container } = render(
      <PageHeader
        title="Churn forecast"
        media={{ name: 'Churn forecast', seed: 'churn', src: '/x.png' }}
      />,
    )
    const img = container.querySelector('.page-header__media img')
    if (!img) throw new Error('cover image not rendered')
    fireEvent.error(img)
    const media = container.querySelector<HTMLElement>('.page-header__media')
    expect(media).toHaveAttribute('data-media', 'monogram')
    expect(media).toHaveTextContent('CF')
    expect(media?.style.background).toBe(`var(--ds-kind-${hueFor('churn')}-soft)`)
  })

  it('tries a cover again when the header returns to a source that failed before', () => {
    const header = (src: string) => (
      <PageHeader title="Churn forecast" media={{ name: 'Churn forecast', src }} />
    )
    const { container, rerender } = render(header('/a.png'))
    const first = container.querySelector('.page-header__media img')
    if (!first) throw new Error('cover image not rendered')
    fireEvent.error(first)
    rerender(header('/b.png'))
    rerender(header('/a.png'))
    expect(container.querySelector('.page-header__media img')).toHaveAttribute('src', '/a.png')
  })

  it('draws an avatar with initials when there is no picture', () => {
    const { container } = render(
      <PageHeader title="Ada Lovelace" media={{ name: 'Ada Lovelace', shape: 'avatar' }} />,
    )
    const media = container.querySelector('.page-header__media')
    expect(media).toHaveAttribute('data-shape', 'avatar')
    expect(media).toHaveTextContent('AL')
  })

  it('places the badges in the title row after the heading', () => {
    render(
      <PageHeader
        title="Revenue"
        badges={
          <>
            <span>Organization</span>
            <span>v1.4.0</span>
          </>
        }
      />,
    )
    const heading = screen.getByRole('heading', { name: 'Revenue' })
    const badges = screen.getByText('Organization').parentElement
    expect(badges).toHaveClass('page-header__badges')
    expect(badges).toHaveTextContent('Organizationv1.4.0')
    expect(heading.parentElement).toHaveClass('page-header__title-row')
    expect(heading.nextElementSibling).toBe(badges)
  })

  it('keeps the back link above the media and title', () => {
    render(
      <PageHeader
        title="Revenue"
        back={{ href: '/marketplace', label: 'Marketplace' }}
        media={{ name: 'Revenue' }}
      />,
    )
    const back = screen.getByRole('link', { name: 'Marketplace' })
    const heading = screen.getByRole('heading', { name: 'Revenue' })
    expect(back.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(back.closest('.page-header__identity')).toBeNull()
    expect(heading.closest('.page-header__identity')).not.toBeNull()
  })
})

describe('PageHeader kind tile and facts', () => {
  it('lays out a kind tile, the text and the actions on one row, with the facts below', () => {
    const { container } = render(
      <PageHeader
        title="Sales orders"
        kind="data"
        facts={[
          { label: 'Tables', value: '4' },
          { label: 'Owner', value: 'Jane Doe', hint: 'Revenue Operations' },
        ]}
      />,
    )
    const head = container.querySelector('.page-header--entity .page-header__head') as HTMLElement
    expect(head.querySelector('[data-kind-tile="data"]')).not.toBeNull()
    expect(screen.getByLabelText('At a glance')).toHaveTextContent('Tables4')
    expect(screen.getByText('Jane Doe')).toHaveAttribute('tabindex', '0')
  })

  it('keeps media beside the title when both media and kind are given', () => {
    const { container } = render(
      <PageHeader title="Revenue" kind="data" media={{ name: 'Revenue', src: '/cover.png' }} />,
    )
    expect(container.querySelector('.page-header--entity')).toBeNull()
    expect(container.querySelector('[data-kind-tile]')).toBeNull()
  })
})

describe('PageHeader action slots and status', () => {
  it('orders the slots secondary, primary, then the menu, after the subtitle', () => {
    const { container } = render(
      <PageHeader
        eyebrow="Data package"
        title="CRM"
        kind="data"
        subtitle="Accounts and pipeline."
        primaryAction={<button type="button">Download locally</button>}
        secondaryAction={<button type="button">Ask Agnes</button>}
        menu={[{ label: 'Manage in Admin', href: '/admin/x' }]}
      />,
    )
    const actions = container.querySelector('.page-header__actions') as HTMLElement
    expect(
      within(actions)
        .getAllByRole('button')
        .map((b) => b.textContent || b.getAttribute('aria-label')),
    ).toEqual(['Ask Agnes', 'Download locally', 'More actions for CRM'])
    const head = container.querySelector('.page-header__head') as HTMLElement
    const order = [...head.children].map((el) => el.className)
    expect(order.indexOf('page-header__subtitle')).toBeLessThan(
      order.indexOf('page-header__actions'),
    )
  })

  it('keeps destructive menu items last', async () => {
    render(
      <PageHeader
        title="Dana Novak"
        menu={[
          { label: 'Delete person', onSelect: () => {}, danger: true },
          { label: 'Reset password', onSelect: () => {} },
        ]}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'More actions for Dana Novak' }))
    const items = await screen.findAllByRole('menuitem')
    expect(items.map((i) => i.textContent)).toEqual(['Reset password', 'Delete person'])
  })

  it('renders one status badge beside the title, with its hint on focus', () => {
    const { container } = render(
      <PageHeader
        title="CRM"
        kind="data"
        status={{ label: 'Not downloaded', hint: 'Download it to query locally.' }}
      />,
    )
    const badges = container.querySelector('.page-header__badges') as HTMLElement
    expect(badges).toHaveTextContent('Not downloaded')
    expect(badges.querySelector('.page-header__status')).toHaveAttribute('tabindex', '0')
  })

  it('renders no actions row when no slot is given', () => {
    const { container } = render(<PageHeader title="CRM" kind="data" />)
    expect(container.querySelector('.page-header__actions')).toBeNull()
  })

  it('leaves the fact band out when it would hold a single fact', () => {
    render(
      <PageHeader title="Finance ledger" kind="data" facts={[{ label: 'Tables', value: '0' }]} />,
    )
    expect(screen.queryByLabelText('At a glance')).toBeNull()
  })
})
