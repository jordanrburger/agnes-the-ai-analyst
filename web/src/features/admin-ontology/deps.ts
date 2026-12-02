import type { Collection, CollectionFiles, Draft, Impact, OntologyClient } from './api'
import type { StepId } from './model'
import type { Adopt, Write } from './useDraftWriter'

export interface ImpactState {
  data: Impact | undefined
  failed: boolean
  retry: () => void
}

export interface StepDeps {
  client: OntologyClient
  draft: Draft
  collections: Collection[] | null
  files: ReadonlyMap<string, CollectionFiles>
  impact: ImpactState
  write: Write
  adopt: Adopt
  goTo: (step: StepId) => void
}
