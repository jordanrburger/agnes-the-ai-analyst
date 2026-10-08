import { StateView } from '../../../patterns'

export const UNAVAILABLE_MESSAGE =
  "You can't open this any more. You may have lost access, or it was deleted."

export function Unavailable() {
  return <StateView state="not_found" message={UNAVAILABLE_MESSAGE} />
}
