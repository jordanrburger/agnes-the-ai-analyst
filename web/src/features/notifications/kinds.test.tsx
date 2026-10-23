import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { InboxMark } from './InboxMark'
import { kindStyle } from './kinds'

describe('kindStyle', () => {
  it.each([
    ['artifact_access_request', null, 'doc', 'library'],
    ['artifact_expiry', null, 'doc', 'library'],
    ['artifact_mention', null, 'doc', 'library'],
    ['artifact_share', null, 'doc', 'library'],
    ['artifact_watch', null, 'doc', 'library'],
    ['artifact_code_review', null, 'doc', 'library'],
    ['store_submission', null, 'plugins', 'plugin'],
    ['store_verification', null, 'plugins', 'plugin'],
    ['admin_queue', 'store_submissions', 'plugins', 'plugin'],
    ['admin_queue', 'store_verification', 'plugins', 'plugin'],
    ['corporate_memory_pending', null, 'memory', 'memory'],
    ['admin_queue', 'memory_items', 'memory', 'memory'],
    ['agent_share_decision', null, 'agent', 'agent'],
    ['agent_share_changed', null, 'agent', 'agent'],
    ['agent_transferred', null, 'agent', 'agent'],
    ['admin_queue', 'agent_share_requests', 'agent', 'agent'],
    ['issue_support_reply', null, 'flag', 'neutral'],
    ['admin_queue', 'issue_reports', 'flag', 'neutral'],
    ['admin_queue', 'studio_suggestions', 'bulb', 'neutral'],
    ['wallet.topup', null, 'wallet', 'neutral'],
    ['something_new', null, 'fallback', 'neutral'],
  ])('draws %s (%s) as %s in the %s tone', (kind, target, glyph, tone) => {
    expect(kindStyle(kind, target)).toMatchObject({ glyph, tone })
  })
})

describe('InboxMark', () => {
  it('draws the kind on the shared kind tile in its kind tone', () => {
    const { container } = render(<InboxMark kind="store_submission" />)
    const tile = container.querySelector<HTMLElement>('[data-kind-tile]')!
    expect(tile.getAttribute('data-kind-tile')).toBe('plugins')
    expect(tile.style.getPropertyValue('--gi-soft')).toBe('var(--ds-kind-plugin-soft)')
    expect(tile.style.getPropertyValue('--gi-size')).toBe('32px')
    expect(tile.querySelector('svg')!.getAttribute('data-agnes-icon')).toBe('plugin')
  })

  it('draws neutral kinds and the wallet on the neutral tile', () => {
    const { container } = render(<InboxMark kind="wallet.topup" />)
    const tile = container.querySelector<HTMLElement>('[data-kind-tile]')!
    expect(tile.getAttribute('data-kind-tile')).toBe('group')
    expect(tile.style.getPropertyValue('--gi-soft')).toBe('var(--ds-surface-sunken)')
  })

  it('keeps the badge and the dimmed state', () => {
    const { container } = render(<InboxMark kind="artifact_share" badge="+3" dimmed />)
    const tile = container.querySelector<HTMLElement>('[data-kind-tile]')!
    expect(tile).toHaveAttribute('data-dimmed')
    expect(tile.querySelector('[data-tile-badge]')).toHaveTextContent('+3')
  })
})
