import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'
import { Plus } from '@keboola/design/icons'
import { createContext, useContext } from 'react'
import { NEW_ARTIFACT_PATH, NEW_REPORT_PATH } from './api'

export const NewArtifactContext = createContext<(() => void) | null>(null)

export const PageWordsContext = createContext(false)

export function NewArtifactButton() {
  const open = useContext(NewArtifactContext)
  const pages = useContext(PageWordsContext)
  const label = (
    <>
      <Plus aria-hidden size={16} />
      {pages ? 'New page' : 'New artifact'}
    </>
  )
  if (open)
    return (
      <Button type="button" variant="primary" size="small" onClick={open}>
        {label}
      </Button>
    )
  return (
    <Button asChild variant="primary" size="small">
      <AppLink href={NEW_ARTIFACT_PATH}>{label}</AppLink>
    </Button>
  )
}

export function NewReportButton() {
  return (
    <Button asChild variant="secondary" size="small">
      <AppLink href={NEW_REPORT_PATH}>New report</AppLink>
    </Button>
  )
}
