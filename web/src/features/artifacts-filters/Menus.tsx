import { Button } from '@keboola/design'
import { Plus } from '@keboola/design/icons'
import { NEW_ARTIFACT_PATH } from './api'

/** The page's primary action on the artifact tabs. Design systems are made
 *  from their own tab, which has its own New design system. */
export function NewArtifactButton() {
  return (
    <Button asChild variant="primary" size="small">
      <a href={NEW_ARTIFACT_PATH}>
        <Plus aria-hidden size={16} />
        New artifact
      </a>
    </Button>
  )
}
