import { currentBrand } from '../../brand'

export type UnavailableAction =
  | 'start'
  | 'settings'
  | 'draft'
  | 'logs'
  | 'ask_owner'
  | 'external'
  | 'retry'
  | null

export interface UnavailableView {
  title: string
  message: string
  action: UnavailableAction
  tone: 'blocked' | 'failed' | 'empty'
  icon: 'stopped' | 'external' | 'unpublished' | 'trash' | 'draft' | 'silent' | null
  also?: 'logs' | 'ask_owner' | null
}

export interface UnavailableInput {
  name: string
  kind: string
  state: string | null | undefined
  stateDetail?: string | null
  isDraft: boolean
  trashed: boolean
  servable: boolean
  canManage: boolean
  isOwner: boolean
  canStart: boolean
  ownerName: string
  hasOwnerEmail: boolean
  answering?: boolean
}

const NOT_SERVED = new Set(['stopped', 'failed', 'error'])

export function ownerLabel(name: string | null | undefined, email: string | null | undefined) {
  return name?.trim() || email?.trim().split('@')[0] || 'the owner'
}

export function unavailableView(app: UnavailableInput): UnavailableView | null {
  const ask = app.hasOwnerEmail ? 'ask_owner' : null
  const brand = currentBrand().full
  if (app.kind === 'linked') {
    return {
      title: `${app.name} runs outside ${brand}`,
      message: `${brand} lists it so people can find it. The service it runs on decides who can open it.`,
      action: 'external',
      tone: 'empty',
      icon: 'external',
    }
  }
  if (app.trashed) {
    return {
      title: `${app.name} is in the trash`,
      message: app.canManage
        ? 'Restore it from its settings to open it again.'
        : `${app.ownerName} moved it to the trash.`,
      action: app.canManage ? 'settings' : null,
      tone: 'blocked',
      icon: 'trash',
    }
  }
  if (app.isDraft) {
    return {
      title: 'This draft opens from its own page',
      message: 'Deploy the draft to try it, then publish it to replace the live app.',
      action: 'draft',
      tone: 'empty',
      icon: 'draft',
    }
  }
  if (app.state === 'created') {
    return app.isOwner
      ? {
          title: 'Not published yet',
          message: `Push code to this app, then deploy it. ${brand} hosts it from there.`,
          action: 'settings',
          tone: 'empty',
          icon: 'unpublished',
        }
      : {
          title: 'Not published yet',
          message: `${app.ownerName} hasn't published ${app.name} yet.`,
          action: app.canManage ? 'settings' : null,
          tone: 'empty',
          icon: 'unpublished',
        }
  }
  if (app.state === 'stopped') {
    return app.canManage
      ? {
          title: `${app.name} is stopped`,
          message: app.canStart
            ? 'Start it again on the version that was live, and everyone who has it pinned gets it back.'
            : 'Deploy it from its settings to start it again.',
          action: app.canStart ? 'start' : 'settings',
          tone: 'empty',
          icon: 'stopped',
        }
      : {
          title: `${app.name} is stopped`,
          message: `${app.ownerName} stopped it. Ask them to start it again.`,
          action: ask,
          tone: 'empty',
          icon: 'stopped',
        }
  }
  if (app.state && NOT_SERVED.has(app.state)) {
    return app.canManage
      ? {
          title: `${app.name} isn't running`,
          message: `${app.stateDetail?.trim() || 'The last deploy failed.'} Check the logs, or roll back to a version that worked.`,
          action: 'logs',
          tone: 'failed',
          icon: null,
        }
      : {
          title: `${app.name} isn't running right now`,
          message: `Ask ${app.ownerName} to take a look.`,
          action: ask,
          tone: 'failed',
          icon: null,
        }
  }
  if (app.state === 'running' && app.answering === false) {
    return app.canManage
      ? {
          title: `${app.name} isn't answering`,
          message: `${brand} shows it as running, but it did not respond. Try again, or check the logs. Redeploying restarts it.`,
          action: 'retry',
          also: 'logs',
          tone: 'failed',
          icon: 'silent',
        }
      : {
          title: `${app.name} isn't answering`,
          message: `It did not respond just now. Try again in a minute, or tell ${app.ownerName}.`,
          action: 'retry',
          also: ask,
          tone: 'failed',
          icon: 'silent',
        }
  }
  if (!app.servable) {
    return {
      title: `${app.name} can't be shown inside ${brand}`,
      message: 'It has no address of its own yet, so only its owner can open it here.',
      action: null,
      tone: 'blocked',
      icon: null,
    }
  }
  return null
}

export function externalHost(url: string | null | undefined): string | null {
  if (!url) return null
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return null
  }
}
