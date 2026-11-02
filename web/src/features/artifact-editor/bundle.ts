import { sessionFetch } from '../../api/sessionExpiry'

const ENTRY = /^\/static\/spa\/assets\/main-[^/?#]+\.js$/

function bundleKey(scope: ParentNode): string {
  return (
    Array.from(scope.querySelectorAll('script[type="module"][src]'))
      .map((script) => script.getAttribute('src') ?? '')
      .find((src) => ENTRY.test(src)) ?? ''
  )
}

export function loadedBundle(scope: ParentNode = document): string {
  return bundleKey(scope)
}

export function bundleFromHtml(html: string): string {
  return bundleKey(new DOMParser().parseFromString(html, 'text/html'))
}

export async function servedBundle(): Promise<string> {
  const response = await sessionFetch(window.location.pathname, {
    credentials: 'same-origin',
    redirect: 'manual',
    headers: { Accept: 'text/html' },
  })
  if (response.status !== 200 || response.redirected || response.type === 'opaqueredirect')
    return ''
  return bundleFromHtml(await response.text())
}

export function bundleChanged(loaded: string, served: string): boolean {
  return loaded !== '' && served !== '' && loaded !== served
}
