import { Badge, Tooltip } from '@keboola/design'

export function BrainArtifactMark({ domainLabel }: { domainLabel?: string | null }) {
  const mark = (
    <Badge variant="pill" color="purple-inverse">
      Brain Artifact
    </Badge>
  )
  if (!domainLabel) return mark
  return (
    <Tooltip tooltip={`In the Brain · ${domainLabel}`} triggerAsChild>
      <span className="tw:inline-flex">{mark}</span>
    </Tooltip>
  )
}
