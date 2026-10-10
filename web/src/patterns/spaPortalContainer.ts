export function spaPortalContainer(): HTMLElement | undefined {
  if (typeof document === 'undefined') return undefined
  return document.querySelector<HTMLElement>('[data-agnes-spa-portal]') ?? undefined
}
