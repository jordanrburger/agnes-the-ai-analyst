import { readBootstrap } from '../../bootstrap'

export const copiedLinkMessage = (savedAudience: string, unsaved: boolean): string =>
  `Link copied. Current access: ${savedAudience}.${unsaved ? ' Your sharing changes are not saved.' : ''}`

export const currentInstanceName = (): string => {
  try {
    return readBootstrap().instance.name
  } catch {
    return 'this instance'
  }
}
