export interface DataPackageDetailTable {
  id: string
  name: string
  description?: string | null
  query_mode: string
  source_type?: string | null
  last_sync?: string | null
  size_bytes: number
  grain?: string | null
  platforms: string[]
  partition_col?: string | null
  history?: string | null
  gotchas: Record<string, unknown>[]
  sample_questions: string[]
}

export interface DataPackageDetail {
  id: string
  slug: string
  name: string
  description?: string | null
  long_description?: string | null
  when_to_use: string[]
  when_not_to_use: string[]
  publisher_kind?: string | null
  category?: string | null
  tags: string[]
  owner_name?: string | null
  owner_team?: string | null
  example_questions: string[]
  tables: DataPackageDetailTable[]
  effective_requirement: string
  in_stack: boolean
  total_size_bytes: number
  badges: string[]
}
