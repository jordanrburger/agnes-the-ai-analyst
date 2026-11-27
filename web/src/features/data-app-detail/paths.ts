export const ADMIN_APPS_PAGE = '/admin/apps'
const APPS_DETAIL = '/apps/detail'

export function underAdmin(pathname: string): boolean {
  return pathname.startsWith(`${ADMIN_APPS_PAGE}/`)
}

export function appDetailPage(slug: string, admin: boolean): string {
  return `${admin ? ADMIN_APPS_PAGE : APPS_DETAIL}/${encodeURIComponent(slug)}`
}

export function useAppDetailPlace() {
  const admin = typeof window !== 'undefined' && underAdmin(window.location.pathname)
  return {
    admin,
    page: (slug: string) => appDetailPage(slug, admin),
    route: admin ? ('/admin/apps/$slug' as const) : ('/apps/detail/$slug' as const),
  }
}
