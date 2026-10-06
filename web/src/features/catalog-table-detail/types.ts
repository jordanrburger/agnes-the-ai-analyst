export interface TableColumn {
  name?: string | null
  type?: string | null
  nullable: boolean
  masked: boolean
}

export interface RelatedTable {
  id: string
  name: string
}

export interface ParentPackage {
  slug: string
  name: string
}

export interface CatalogTableDetail {
  id: string
  name: string
  description?: string | null
  color?: string | null
  icon?: string | null
  query_mode: string
  source_type?: string | null
  rows?: number | null
  size_bytes?: number | null
  last_sync?: string | null
  columns: TableColumn[]
  parent_packages: ParentPackage[]
  pairs_well_with: RelatedTable[]
  sample_questions: string[]
  things_to_know: string
}
