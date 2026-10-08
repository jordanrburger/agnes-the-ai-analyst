import { describe, expect, it } from 'vitest'
import { matchesTemplate, servedAsSpa, templateToRouterPath } from './routePattern'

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
})
