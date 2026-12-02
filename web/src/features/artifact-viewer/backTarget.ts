import type { AnyRouter } from '@tanstack/react-router'

interface Visit {
  href: string
  title: string
}

const visits = new Map<number, Visit>()

export function rememberVisits(router: Pick<AnyRouter, 'subscribe'>): () => void {
  return router.subscribe('onBeforeNavigate', ({ fromLocation }) => {
    if (!fromLocation) return
    visits.set(fromLocation.state.__TSR_index, {
      href: fromLocation.href,
      title: typeof document === 'undefined' ? '' : document.title,
    })
  })
}

export function visitAt(index: number): Visit | null {
  return visits.get(index) ?? null
}

export function pageName(title: string): string {
  return title.split(' — ')[0]?.trim() ?? ''
}

export interface BackTarget {
  label: string
  href: string
  back: boolean
}

export function backTarget(
  previous: Visit | null,
  fallback: { label: string; href: string },
): BackTarget {
  const name = previous ? pageName(previous.title) : ''
  if (!previous || !name) return { ...fallback, label: `Back to ${fallback.label}`, back: false }
  return { label: `Back to ${name}`, href: previous.href, back: true }
}

const MAX_STEPS = 50

export function stepBackOut(path: string): void {
  let left = MAX_STEPS
  const onPop = () => {
    left -= 1
    if (window.location.pathname === path && left > 0) window.history.back()
    else window.removeEventListener('popstate', onPop)
  }
  window.addEventListener('popstate', onPop)
  window.history.back()
}
