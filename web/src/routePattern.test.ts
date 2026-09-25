import { describe, expect, it } from 'vitest'
import { matchesTemplate, templateToRouterPath } from './routePattern'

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
})
