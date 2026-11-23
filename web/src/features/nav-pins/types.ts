export type NavPinKind = 'app' | 'app_tab'

export interface NavPin {
  id: string
  kind: NavPinKind
  app_slug: string
  app_name: string
  tab_id?: string | null
  tab_label?: string | null
  href: string
}

export interface NavPinList {
  pins: NavPin[]
  limit: number
}

export interface NavPinTarget {
  kind: NavPinKind
  app_slug: string
  tab_id?: string | null
}
