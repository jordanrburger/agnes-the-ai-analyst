import { describe, expect, it } from 'vitest'
import { externalHost, ownerLabel, unavailableView, type UnavailableInput } from './unavailable'

const base: UnavailableInput = {
  name: 'CFO Daily OS',
  kind: 'hosted',
  state: 'running',
  stateDetail: null,
  isDraft: false,
  trashed: false,
  servable: true,
  canManage: false,
  isOwner: false,
  canStart: true,
  ownerName: 'Roman Novák',
  hasOwnerEmail: true,
}

describe('unavailableView', () => {
  it('shows nothing for a running app that can be served', () => {
    expect(unavailableView(base)).toBeNull()
  })

  it('offers Start to people who manage a stopped app', () => {
    const view = unavailableView({ ...base, state: 'stopped', canManage: true })
    expect(view?.action).toBe('start')
    expect(view?.title).toBe('CFO Daily OS is stopped')
  })

  it('sends managers to settings when there is no live version to start', () => {
    expect(
      unavailableView({ ...base, state: 'stopped', canManage: true, canStart: false })?.action,
    ).toBe('settings')
  })

  it('points a viewer of a stopped app at the owner', () => {
    const view = unavailableView({ ...base, state: 'stopped' })
    expect(view?.action).toBe('ask_owner')
    expect(view?.message).toContain('Roman Novák stopped it')
  })

  it('drops the ask action when the owner has no email', () => {
    expect(unavailableView({ ...base, state: 'error', hasOwnerEmail: false })?.action).toBeNull()
  })

  it('sends managers of a failed app to the logs with the failure reason', () => {
    const view = unavailableView({
      ...base,
      state: 'error',
      stateDetail: 'Missing KBC_TOKEN.',
      canManage: true,
    })
    expect(view?.action).toBe('logs')
    expect(view?.tone).toBe('failed')
    expect(view?.message.startsWith('Missing KBC_TOKEN.')).toBe(true)
  })

  it('explains an unpublished app differently for managers and viewers', () => {
    expect(
      unavailableView({ ...base, state: 'created', canManage: true, isOwner: true })?.message,
    ).toContain('Push code')
    expect(unavailableView({ ...base, state: 'created', canManage: true })?.message).toBe(
      "Roman Novák hasn't published CFO Daily OS yet.",
    )
    expect(unavailableView({ ...base, state: 'created' })?.message).toBe(
      "Roman Novák hasn't published CFO Daily OS yet.",
    )
  })

  it('opens a linked app on the service it runs on', () => {
    expect(unavailableView({ ...base, kind: 'linked', state: 'linked' })?.action).toBe('external')
  })

  it('says a running app is not answering, with logs for managers and the owner for viewers', () => {
    const manager = unavailableView({ ...base, answering: false, canManage: true })
    expect(manager?.title).toBe("CFO Daily OS isn't answering")
    expect(manager?.action).toBe('retry')
    expect(manager?.also).toBe('logs')
    const viewer = unavailableView({ ...base, answering: false })
    expect(viewer?.also).toBe('ask_owner')
    expect(viewer?.message).toContain('Roman Novák')
  })

  it('does not call an app silent before the check has answered', () => {
    expect(unavailableView({ ...base, answering: undefined })).toBeNull()
  })

  it('keeps the no-address case for apps that cannot be served', () => {
    expect(unavailableView({ ...base, servable: false })?.tone).toBe('blocked')
  })
})

describe('ownerLabel', () => {
  it('prefers the name, then the email, then a generic word', () => {
    expect(ownerLabel('Roman Novák', 'r@example.com')).toBe('Roman Novák')
    expect(ownerLabel('', 'r@example.com')).toBe('r')
    expect(ownerLabel(null, null)).toBe('the owner')
  })
})

describe('externalHost', () => {
  it('returns the readable host of a linked app', () => {
    expect(externalHost('https://www.reports.example.com/groups/x')).toBe('reports.example.com')
    expect(externalHost('not a url')).toBeNull()
  })
})
