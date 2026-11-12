const POLL_VISIBLE_MS = 3000
const POLL_HIDDEN_MS = 15000
const LIST_VISIBLE_MS = 15000
const LIST_HIDDEN_MS = 60000
const MAX_BACKOFF = 20

export const backoffDelay = (base: number, failures: number, random: number): number => {
  const factor = failures > 0 ? Math.min(2 ** failures, MAX_BACKOFF) : 1
  return Math.round(base * factor * (0.8 + random * 0.4))
}

export const pollDelay = (visible: boolean, failures: number, random = Math.random()): number =>
  backoffDelay(visible ? POLL_VISIBLE_MS : POLL_HIDDEN_MS, failures, random)

export const listDelay = (visible: boolean, failures: number, random = Math.random()): number =>
  backoffDelay(visible ? LIST_VISIBLE_MS : LIST_HIDDEN_MS, failures, random)
