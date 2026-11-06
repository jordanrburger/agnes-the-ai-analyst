import { randomUuid } from './uuid'

if (typeof crypto.randomUUID !== 'function') {
  Object.defineProperty(crypto, 'randomUUID', { value: randomUuid, configurable: true })
}
