import { Button, FormGroup, Label, Select } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { ApiError } from '../../api/errors'
import { AppLink, ConfirmAction, EditableRows, Note, StateView, TitleCell } from '../../patterns'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi } from './api'

type Curation = Awaited<ReturnType<ArtifactDetailApi['collectionCuration']>>
type Members = Awaited<ReturnType<ArtifactDetailApi['collectionMembers']>>

export function CollectionCuration({
  client,
  artifactId,
  readerUrl,
  members,
}: {
  client: ArtifactDetailApi
  artifactId: string
  readerUrl: string | null | undefined
  members: Members | undefined
}) {
  const curation = useQuery({
    queryKey: ['artifact-detail', artifactId, 'collection-curation'],
    queryFn: () => client.collectionCuration(artifactId),
  })
  if (curation.isPending) return <StateView state="loading" message="Loading collection settings" />
  if (curation.error && !curation.data)
    return (
      <Note
        tone="neutral"
        icon="danger"
        details={{ summary: 'Technical details', body: curation.error.message }}
        actions={[{ label: 'Retry', onClick: () => void curation.refetch() }]}
      >
        Could not load collection settings. Retry to continue.
      </Note>
    )
