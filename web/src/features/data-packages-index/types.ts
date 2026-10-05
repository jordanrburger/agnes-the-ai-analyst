import type { components } from '../../api/schema'

// The generated names carry an `Inventory` prefix because the package DETAIL
// read model already owns `OverviewPackage` / `OverviewShare` / `OverviewTable`
// in the OpenAPI namespace (app/services/data_packages_overview.py). Aliased
// here to the names this feature reads naturally.
export type DataPackagesOverview = components['schemas']['DataPackagesOverview']
export type OverviewPackage = components['schemas']['InventoryPackage']
export type OverviewDomain = components['schemas']['InventoryDomain']
export type OverviewShare = components['schemas']['InventoryShare']
export type OverviewTable = components['schemas']['InventoryTable']
