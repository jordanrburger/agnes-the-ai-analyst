import { describe, expect, it } from 'vitest'
import { leavesShell, matchesTemplate, servedAsSpa, templateToRouterPath } from './routePattern'

describe('routePattern', () => {
  it('spells a FastAPI template the TanStack way', () => {
    expect(templateToRouterPath('/admin/data-packages/{package_id}')).toBe(
      '/admin/data-packages/$package_id',
    )
    expect(templateToRouterPath('/admin/knowledge-digests')).toBe('/admin/knowledge-digests')
  })
  it('matches one segment per parameter, never a slash', () => {
    expect(matchesTemplate('/admin/data-packages/{package_id}', '/admin/data-packages/pkg_1')).toBe(
      true,
    )
    expect(
      matchesTemplate('/admin/data-packages/{package_id}', '/admin/data-packages/pkg_1/edit'),
    ).toBe(false)
    expect(matchesTemplate('/admin/data-packages/{package_id}', '/admin/data-packages/')).toBe(
      false,
    )
    expect(matchesTemplate('/admin/knowledge-digests', '/admin/knowledge-digests')).toBe(true)
  })
  it('treats regex metacharacters in a template literally', () => {
    expect(matchesTemplate('/a.b/{x}', '/aXb/1')).toBe(false)
  })
  it('reads a trailing FastAPI path converter as the splat it serves', () => {
    const template = '/semantic-layer/{slug}/{_splat:path}'
    expect(matchesTemplate(template, '/semantic-layer/gates_model/dataset:orders')).toBe(true)
    expect(matchesTemplate(template, '/semantic-layer/acme/dataset/orders')).toBe(true)
    expect(matchesTemplate(template, '/semantic-layer/acme/')).toBe(false)
    expect(matchesTemplate(template, '/semantic-layer/acme')).toBe(false)
  })
  it('matches a trailing splat segment against the rest of the path, slashes included', () => {
    expect(matchesTemplate('/semantic-layer/{slug}/$', '/semantic-layer/acme/orders')).toBe(true)
    expect(matchesTemplate('/semantic-layer/{slug}/$', '/semantic-layer/acme/dataset/orders')).toBe(
      true,
    )
    expect(matchesTemplate('/semantic-layer/{slug}/$', '/semantic-layer/acme/')).toBe(false)
    expect(matchesTemplate('/semantic-layer/{slug}/$', '/semantic-layer/acme')).toBe(false)
  })
  it('gives a literal sibling the server serves first to the server, not to the template', () => {
    const routes = [
      {
        path: '/admin/data-packages/{package_id}',
        spa: true,
        literal_siblings: ['/admin/data-packages/new'],
      },
    ]
    expect(servedAsSpa(routes, '/admin/data-packages/pkg_1')).toBe(true)
    expect(servedAsSpa(routes, '/admin/data-packages/new')).toBe(false)
  })
  it('never serves a spa: false entry, literal or template', () => {
    expect(servedAsSpa([{ path: '/x', spa: false }], '/x')).toBe(false)
    expect(servedAsSpa([{ path: '/x/{id}', spa: false, literal_siblings: [] }], '/x/1')).toBe(false)
  })
  it('lets the browser follow a link that would only end in a full page load', () => {
    const routes = [
      { path: '/settings/profile', spa: true },
      { path: '/settings/notifications', spa: true },
      { path: '/me/personal-agent', spa: true },
      { path: '/login', spa: true, chrome: 'bare' as const },
    ]
    const from = '/settings/profile'
    expect(leavesShell(routes, from, '/settings/notifications', false)).toBe(false)
    expect(leavesShell(routes, from, '/settings/notifications#phone', false)).toBe(false)
    expect(leavesShell(routes, from, '/me/artifact-watches', false)).toBe(true)
    expect(leavesShell(routes, from, '/me/personal-agent', false)).toBe(false)
    expect(leavesShell(routes, from, '/login', false)).toBe(true)
    expect(leavesShell(routes, from, '/login', true)).toBe(false)
    expect(leavesShell(routes, from, 'https://example.com/docs', false)).toBe(true)
  })
  it('loads the page when a link crosses between a full-screen page and a regular one', () => {
    const routes = [
      { path: '/artifacts', spa: true },
      { path: '/artifacts/{artifact_id}', spa: true, app_screen: true },
      { path: '/artifacts/edit/{working_copy_id}', spa: true, app_screen: true },
    ]
    const viewer = '/artifacts/{artifact_id}'
    expect(leavesShell(routes, viewer, '/artifacts?topic=%22q3%22', false)).toBe(true)
    expect(leavesShell(routes, viewer, '/artifacts/edit/wc1', false)).toBe(false)
    expect(leavesShell(routes, '/artifacts', '/artifacts/a1', false)).toBe(true)
    expect(leavesShell(routes, viewer, '/artifacts', true)).toBe(false)
  })
})
