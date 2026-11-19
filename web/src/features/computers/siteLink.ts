import { readBootstrap } from '../../bootstrap'

let switchOn: boolean | undefined

export function computerSiteLinkOn(): boolean {
  if (typeof document === 'undefined') return false
  if (switchOn === undefined) {
    try {
      switchOn = readBootstrap().switches?.computer_site_link === true
    } catch {
      switchOn = false
    }
  }
  return switchOn
}
