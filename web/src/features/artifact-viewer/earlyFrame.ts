import { currentIdentity } from '../../api/identityChange'
import { earlyFrame, type EarlyFrame } from '../../artifactOpen'
import { documentHash, linkLanguage } from './arrival'

export const SPARE_SRC_MAX_AGE_MS = 100_000

type Movable = HTMLElement & { moveBefore?: (node: Node, child: Node | null) => void }

export function matchEarlyFrame(
  id: string,
  location: { search: string; hash: string },
): EarlyFrame | null {
  const early = earlyFrame()
  return early &&
    early.state === 'waiting' &&
    early.artifact === id &&
    early.identity === currentIdentity() &&
    early.lang === linkLanguage(location.search) &&
    early.hash === documentHash(location.hash) &&
    Date.now() - early.at < SPARE_SRC_MAX_AGE_MS
    ? early
    : null
}

export function adoptEarlyFrame(early: EarlyFrame, slot: HTMLElement): HTMLIFrameElement | null {
  const { iframe } = early
  if (early.state === 'claimed') return iframe?.parentNode === slot ? iframe : null
  if (early.state !== 'waiting' || !iframe) return null
  if (early.identity !== currentIdentity()) {
    early.dispose()
    return null
  }
  const home = iframe.parentElement
  try {
    const target = slot as Movable
    if (!target.moveBefore) throw new TypeError('moveBefore is missing')
    target.moveBefore(iframe, null)
  } catch {
    early.dispose()
    return null
  }
  early.state = 'claimed'
  home?.remove()
  return iframe
}

export function spareEarlySrc(early: EarlyFrame): string | null {
  if (early.state !== 'waiting' || early.iframe) return null
  const usable =
    early.identity === currentIdentity() && Date.now() - early.at < SPARE_SRC_MAX_AGE_MS
  early.dispose()
  early.started ||= usable
  return usable ? early.src + early.hash : null
}

export function takeEarlierRead(id: string): EarlyFrame['last_read'] | undefined {
  const early = earlyFrame()
  if (!early?.started || early.artifact !== id || early.identity !== currentIdentity())
    return undefined
  early.started = false
  return early.last_read
}

export function takeSnapshot(early: EarlyFrame): EarlyFrame['snapshot'] {
  early.stop()
  return early.snapshot
}
