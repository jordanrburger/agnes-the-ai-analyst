import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { KindTile } from './KindTile'
import { TONES, kindStyle } from './kinds'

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
    ['agent_schedule_attention', null, 'agent', 'agent'],
    ['agent_share_decision', null, 'agent', 'agent'],
    ['agent_share_changed', null, 'agent', 'agent'],
    ['admin_queue', 'agent_share_requests', 'agent', 'agent'],
    ['issue_support_reply', null, 'flag', 'neutral'],
    ['admin_queue', 'issue_reports', 'flag', 'neutral'],
    ['admin_queue', 'studio_suggestions', 'bulb', 'neutral'],
    ['wallet.topup', null, 'wallet', 'neutral'],
    ['something_new', null, 'fallback', 'neutral'],
  ])('draws %s (%s) as %s in the %s tone', (kind, target, glyph, tone) => {
    expect(kindStyle(kind, target)).toMatchObject({ glyph, tone })
  })

  it('colours tiles with the --ds-kind-* tokens only, never severity or --ds-resource-*', () => {
    const used = JSON.stringify(TONES)
    expect(used).not.toContain('--ds-resource-')
    expect(used).not.toContain('--ds-accent-')
    expect(Object.keys(TONES).sort()).toEqual(['agent', 'library', 'memory', 'neutral', 'plugin'])
  })
})

describe('KindTile', () => {
  it('draws the platform glyph sized to the tile, in the kind colour', () => {
    const { container } = render(
      <KindTile kind="store_submission" size={28} glyph={16} radius={8} />,
    )
    const tile = container.querySelector<HTMLElement>('[data-kind-tile]')!
    expect(tile.style.background).toBe('var(--ds-kind-plugin-soft)')
    expect(tile.style.color).toBe('var(--ds-kind-plugin-mark, var(--ds-kind-plugin))')
    const svg = tile.querySelector('svg')!
    expect(svg.getAttribute('width')).toBe('16')
    expect(svg.getAttribute('data-agnes-icon')).toBe('plugin')
  })

  it('keeps the badge and the dimmed state', () => {
    const { container } = render(
      <KindTile kind="artifact_share" size={28} glyph={16} radius={8} badge="+3" dimmed />,
    )
    const tile = container.querySelector<HTMLElement>('[data-kind-tile]')!
    expect(tile.style.opacity).toBe('0.7')
    expect(tile.querySelector('[data-tile-badge]')).toHaveTextContent('+3')
  })
})
