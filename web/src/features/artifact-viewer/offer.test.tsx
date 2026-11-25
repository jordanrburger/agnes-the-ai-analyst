import { describe, expect, it, vi } from 'vitest'
import type { OwnershipOffer } from '../ownership-transfer/api'
import { offerItems, type OfferAnswer } from './offer'

function offer(id: string, status: OwnershipOffer['status'] = 'pending'): OwnershipOffer {
  return {
    id,
    status,
    artifact_id: 'a1',
    created_at: '2026-11-13T10:00:00Z',
    message: '',
    target_can_open: true,
    from_user: { id: 'u-dana', name: 'Dana' },
    to_user: { id: 'u-me', name: 'Ada' },
  } as OwnershipOffer
}

function answer(over: Partial<OfferAnswer> = {}): OfferAnswer {
  return { settled: null, pending: false, decide: vi.fn(), ...over }
}

describe('ownership offer in the viewer notice', () => {
  it('says how the answered offer settled while that offer is still the one shown', () => {
    const items = offerItems(
      offer('o1', 'declined'),
      false,
      answer({ settled: offer('o1', 'declined') }),
    )
    expect(items.map((i) => i.title)).toEqual([
      'You declined the offer. The current owner is told.',
    ])
  })

  it('shows a new pending offer with Accept and Decline after an earlier one was declined', () => {
    const decide = vi.fn()
    const items = offerItems(
      offer('o2'),
      false,
      answer({ settled: offer('o1', 'declined'), decide }),
    )
    expect(items).toHaveLength(1)
    expect(items[0]!.title).toBe('Dana offers you ownership of this artifact')
    expect(items[0]!.action?.label).toBe('Accept')
    expect(items[0]!.secondary?.label).toBe('Decline')
    items[0]!.action?.onClick?.()
    expect(decide).toHaveBeenCalledWith('o2', 'accept')
  })

  it('shows nothing to the owner or when no offer is pending', () => {
    expect(offerItems(offer('o1'), true, answer())).toEqual([])
    expect(offerItems(offer('o1', 'cancelled'), false, answer())).toEqual([])
    expect(offerItems(null, false, answer())).toEqual([])
  })
})
