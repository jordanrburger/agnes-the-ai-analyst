const OPEN = 'agnes:computer-dock-open'

export const openDock = (computerId: string) =>
  document.dispatchEvent(new CustomEvent<string>(OPEN, { detail: computerId }))

export function onDockOpen(listener: (computerId: string) => void): () => void {
  const handle = (event: Event) => listener((event as CustomEvent<string>).detail)
  document.addEventListener(OPEN, handle)
  return () => document.removeEventListener(OPEN, handle)
}

export function computerPageHref(computerId: string, from: string | null): string {
  const params = new URLSearchParams({ computer: computerId })
  if (from?.startsWith('/') && !from.startsWith('//')) params.set('from', from)
  return `/computers?${params.toString()}`
}

export function currentPath(): string {
  return `${window.location.pathname}${window.location.search}`
}
