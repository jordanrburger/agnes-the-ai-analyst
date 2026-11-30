export interface AppMenuItem {
  tab_id: string
  label: string
  path: string
  href: string
  aliases?: string[]
}

export interface AppMenuSection {
  app_slug: string
  app_name: string
  label: string
  items: AppMenuItem[]
  covers?: string[]
  more?: AppMenuItem[]
}

export interface AppMenuList {
  sections: AppMenuSection[]
}

export interface AppMenuSave {
  label: string
  tab_ids: string[]
  position: number
}
