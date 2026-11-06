import type { HomePin, UsageCandidate } from './api'

export const USAGE_GROUP = 'Usage'

export const usageSource = (scope: UsageCandidate['scope'] | null | undefined) =>
  scope === 'instance' ? 'Everyone on this instance' : 'Just you'

export const pinSource = (pin: HomePin, fallback: string) =>
  pin.kind === 'usage' ? usageSource(pin.usage_scope) : fallback

export const USAGE_UNAVAILABLE: Record<string, { title: string; message: string }> = {
  removed: {
    title: 'This number was removed',
    message: 'This usage number is no longer offered.',
  },
  no_access: {
    title: 'You can’t see this number anymore',
    message: 'Numbers for the whole instance are shown to admins only.',
  },
  usage_off: {
    title: 'Usage numbers are off',
    message: 'An admin turned usage numbers off on this instance.',
  },
}
