import { Button } from '@keboola/design'
import { AppLink, Note, type StateMessage } from '../../patterns'
import { useBrand } from '../../brand'
import type { PeopleSearchResponse } from './model'

export const PEOPLE_SUBTITLE =
  'Who is who, who reports to whom and what each person answers for. Someone the directory does not know yet reads “Not in the directory”.'

export const accountsOnly = (brandName: string) =>
  `The Directory has not been imported yet, so only ${brandName} accounts are listed.`

export function emptyMessage({
  directoryEmpty,
  unavailable,
}: {
  directoryEmpty: boolean
  unavailable: PeopleSearchResponse['view_unavailable']
}): StateMessage {
  if (directoryEmpty)
    return {
      title: 'Nobody is in the directory yet',
      message: 'An admin imports an HR export.',
    }
  if (unavailable === 'not_in_directory')
    return {
      title: 'No unit to show',
      message: 'You are not in the directory yet, so there is no unit to show.',
    }
  return {
    title: 'Nobody is listed here',
    message: 'People appear here once the directory places them in this view.',
  }
}

export function emptyAdminAction() {
  return (
    <Button asChild variant="primary">
      <AppLink href="/admin/directory">Open Admin → Directory</AppLink>
    </Button>
  )
}

export function AccountsOnlyNote() {
  const brand = useBrand()
  return (
    <Note tone="neutral" action={{ label: 'Open Admin → Directory', href: '/admin/directory' }}>
      {accountsOnly(brand.full)}
    </Note>
  )
}
