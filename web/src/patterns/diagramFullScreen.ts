import { readBootstrap } from '../bootstrap'

let switchOn: boolean | undefined

export function diagramFullScreenOn(): boolean {
  if (typeof document === 'undefined') return false
  if (switchOn === undefined) {
    try {
      switchOn = readBootstrap().switches?.diagram_full_screen === true
    } catch {
      switchOn = false
    }
  }
  return switchOn
}
