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
    ['issue_awaiting_reply', null, 'flag', 'neutral'],
    ['admin_queue', 'issue_reports', 'flag', 'neutral'],
    ['admin_queue', 'studio_suggestions', 'bulb', 'neutral'],
    ['wallet.topup', null, 'wallet', 'neutral'],
    ['something_new', null, 'fallback', 'neutral'],
  ])('draws %s (%s) as %s in the %s tone', (kind, target, glyph, tone) => {
    expect(kindStyle(kind, target)).toMatchObject({ glyph, tone })
  })
})

describe('kindStyle labels', () => {
  it.each([
    ['decision_confirmation_requested', 'Decision waiting for your confirmation'],
    ['decision_rejected', 'Decision not confirmed'],
    ['decision_retired', 'Decision retired'],
    ['decision_linked', 'Your decision answers a request'],
    ['decision_request_routed', 'Decision request in your area'],
    ['decision_request_draft', 'Your agent drafted a request'],
    ['decision_request_resolved', 'Decision request answered'],
    ['metric_owner', 'Metric needs your attention'],
    ['certified_query_recertified', 'Certified query certified again'],
    ['certification_request_resolved', 'Your certification request'],
    ['memory_sensitive_archive', 'What Agnes remembers'],
    ['semantic_sync_prune_skipped', 'Semantic layer sync'],
    ['knowledge_report', 'Reported in Brain'],
    ['knowledge_report_resolved', 'Your report was resolved'],
  ])('names %s in plain words', (kind, label) => {
    expect(kindStyle(kind).label).toBe(label)
  })
})

describe('InboxMark', () => {
  it('draws the kind on the shared kind tile with its kind icon', () => {
    const { container } = render(<InboxMark kind="store_submission" />)
    const tile = container.querySelector<HTMLElement>('[data-kind-tile]')!
    expect(tile.getAttribute('data-kind-tile')).toBe('plugins')
    expect(tile.querySelector('svg')!.getAttribute('data-agnes-icon')).toBe('plugin')
  })

  it('draws neutral kinds and the wallet on the neutral tile', () => {
    const { container } = render(<InboxMark kind="wallet.topup" />)
    const tile = container.querySelector<HTMLElement>('[data-kind-tile]')!
    expect(tile.getAttribute('data-kind-tile')).toBe('group')
  })

  it('keeps the badge and the dimmed state', () => {
    const { container } = render(<InboxMark kind="artifact_share" badge="+3" dimmed />)
    const tile = container.querySelector<HTMLElement>('[data-kind-tile]')!
    expect(tile).toHaveAttribute('data-dimmed')
    expect(tile.querySelector('[data-tile-badge]')).toHaveTextContent('+3')
  })
})
