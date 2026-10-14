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
  return (
    <>
      <Badge color={removed ? 'amber-inverse' : 'gray-inverse'}>{section}</Badge>
      {breaking && <Badge color="red">Breaking</Badge>}
    </>
  )
}

export function CurrentVersionTag() {
  return <Badge color="green-inverse">Your version</Badge>
}
