import { Badge } from '@keboola/design'

export function EntryTag({
  section,
  breaking,
  removed,
}: {
  section: string
  breaking: boolean
  removed: boolean
}) {
  if (breaking) return <Badge color="red">Breaking</Badge>
  if (removed) return <Badge color="amber-inverse">{section}</Badge>
  return null
}

export function CurrentVersionTag() {
  return <Badge color="green-inverse">Your version</Badge>
}
