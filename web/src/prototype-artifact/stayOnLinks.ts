const modified = (event: MouseEvent) =>
  event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey

export const stayOnLinks = (push: (href: string) => void) => (event: MouseEvent) => {
  if (event.defaultPrevented || modified(event)) return
  const anchor = event.target instanceof Element ? event.target.closest('a[href]') : null
  if (!(anchor instanceof HTMLAnchorElement) || anchor.hasAttribute('download')) return
  const url = new URL(anchor.href, document.baseURI)
  if (url.host !== location.host || url.protocol !== location.protocol) return
  event.preventDefault()
  push(url.pathname + url.search + url.hash)
}
