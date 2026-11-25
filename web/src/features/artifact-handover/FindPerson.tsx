import { FormGroup, Label } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { AdminPersonPicker } from './AdminPersonPicker'
import type { HandoverPerson } from './types'

export function FindPerson({
  api,
  onPick,
}: {
  api: ApiClient
  onPick: (person: HandoverPerson) => void
}) {
  return (
    <FormGroup>
      <Label htmlFor="handover-find">Find a person</Label>
      <AdminPersonPicker
        api={api}
        id="handover-find"
        label="Find a person"
        placeholder="Open anyone's artifacts by name or email"
        value={null}
        onChange={(person) =>
          person && onPick({ id: person.id, email: person.email, name: person.name })
        }
      />
    </FormGroup>
  )
}
