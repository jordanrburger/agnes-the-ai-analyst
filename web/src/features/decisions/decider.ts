import type { FormField, FormValues } from '../../patterns/FormPage'
import type { DecisionsClient } from './api'

export interface DeciderMe {
  id: string | null
  email: string | null
  name?: string | null
}

export function deciderField(
  client: DecisionsClient,
  me: DeciderMe,
  options: {
    visibleWhen?: (values: FormValues) => boolean
    help?: string
    areaOf?: (values: FormValues) => string | undefined
  } = {},
): FormField {
  const { visibleWhen, areaOf } = options
  return {
    kind: 'person',
    name: 'decided_by_user_id',
    label: 'Decided by',
    source: (values) => `decision-deciders:${areaOf?.(values) ?? ''}`,
    initial: me.id ? { id: me.id, email: me.email ?? '', name: me.name } : null,
    placeholder: 'You, unless you pick someone else',
    search: async (term, values) =>
      (await client.people(term, areaOf?.(values))).map((person) => ({
        id: person.id,
        email: person.email,
        name: person.name,
      })),
    help:
      options.help ??
      'Someone else decided it? Pick them; it stays pending, and binds nothing, until they confirm.',
    visibleWhen,
  }
}
