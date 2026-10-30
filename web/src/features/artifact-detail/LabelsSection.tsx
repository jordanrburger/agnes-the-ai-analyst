import { useQuery } from '@tanstack/react-query'
import { TagsEditor } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { ArtifactDetailApi } from './api'
import { KEYS } from './api'

export interface LabelsSectionProps {
  client: ArtifactDetailApi
  artifactId: string
  labels: string[] | null | undefined
  trashed: boolean
  onSaved: (labels: string[]) => void
}

export function LabelsSection({
  client,
  artifactId,
  labels,
  trashed,
  onSaved,
}: LabelsSectionProps) {
  const counts = useQuery({
    queryKey: KEYS.tagCounts,
    queryFn: client.tagCounts,
    enabled: !trashed,
  })
  if (trashed)
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Labels can&rsquo;t be changed while it is in the trash.
      </p>
    )
  if (!labels)
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Labels aren&rsquo;t available for this account.
      </p>
    )
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Only you see your labels. Tags, set in the Summary and tags section, are public.
      </p>
      <TagsEditor
        value={labels}
        tagCounts={counts.data ?? []}
        onChange={async (change) => {
          const saved = await client.setTags(artifactId, change).catch((error: unknown) => {
            toast('Could not save your tags', 'error')
            throw error
          })
          onSaved(saved.tags)
          return saved
        }}
      />
    </div>
  )
}
