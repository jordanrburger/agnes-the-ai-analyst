import { readBootstrap } from '../../bootstrap'

export const copiedLinkMessage = (
  savedAudience: string,
  unsaved: boolean,
  what = 'Link copied.',
): string =>
  `${what} Current access: ${savedAudience}.${unsaved ? ' Your sharing changes are not saved.' : ''}`

export const linkVersionHint = (v: {
  showing: number
  current: number
  currentIsNewest: boolean
}) =>
  v.currentIsNewest
    ? `You’re reading v${v.showing}. Copy link opens the latest version, v${v.current}.`
    : `You’re reading v${v.showing}. Copy link opens v${v.current}, the version readers see.`

export const currentInstanceName = (): string => {
  try {
    return readBootstrap().instance.name
  } catch {
    return 'this instance'
  }
}
