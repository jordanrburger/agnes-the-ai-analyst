import { describe, expect, it } from 'vitest'
import { noticeFacts } from './ReviewTab'

describe('noticeFacts', () => {
  it('names only the providers whose status is a departure, with their own word', () => {
    expect(
      noticeFacts({
        person_id: 'p1',
        email: 'ada@x.com',
        held_by: 'hr',
        admin_held: false,
        providers: [
          { source: 'sync:entra', account_status: 'active', departure: false },
          { source: 'sync:google', account_status: 'suspended', departure: true },
          { source: 'sync:okta', account_status: 'deleted', departure: true },
        ],
      }),
    ).toBe('ada@x.com · suspended in Google, active in hr · deleted in Okta, active in hr')
  })
})
