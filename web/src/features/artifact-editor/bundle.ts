import { sessionFetch } from '../../api/sessionExpiry'

const BUNDLE_PATH = '/static/spa/'

function bundleKey(scope: ParentNode): string {
  return Array.from(scope.querySelectorAll('script[type="module"][src]'))
    .map((script) => script.getAttribute('src') ?? '')
    .filter((src) => src.includes(BUNDLE_PATH))
    .sort()
    .join('\n')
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
    headers: { Accept: 'text/html' },
  })
  if (!response.ok) return ''
  return bundleFromHtml(await response.text())
}

export function bundleChanged(loaded: string, served: string): boolean {
  return loaded !== '' && served !== '' && loaded !== served
}
