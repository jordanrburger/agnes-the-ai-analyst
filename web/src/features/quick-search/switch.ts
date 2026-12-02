import { readBootstrap } from '../../bootstrap'

export const quickSearchOn = (): boolean => {
  if (typeof document === 'undefined') return false
  try {
    return readBootstrap().switches?.quick_search === true
  } catch {
    return false
  }
}
