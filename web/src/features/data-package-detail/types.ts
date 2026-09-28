import type { components } from '../../api/schema'

export type PackageOverview = components['schemas']['PackageOverview']
export type OverviewPackage = components['schemas']['OverviewPackage']
export type OverviewTable = components['schemas']['OverviewTable']
export type OverviewTableMode = components['schemas']['OverviewTableMode']
export type OverviewShare = components['schemas']['OverviewShare']
export type OverviewDelivery = components['schemas']['OverviewDelivery']
export type OverviewPreview = components['schemas']['OverviewPreview']
export type OverviewGroup = components['schemas']['OverviewGroup']

/** The three query params the page's own route reads — matches
    `app/api/data_packages.py`'s `get_data_package_overview` aliases exactly
    (`from`/`user`/`group`), NOT the plan's own `from?: 'group'` typo: the
    route compares against `"simulate"` and `"access"`, never `"group"`. */
export interface OverviewSearch {
  from?: 'simulate' | 'access'
  user?: string
  group?: string
}
