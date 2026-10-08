import { StateView } from '../../../patterns'
import { UNAVAILABLE_TEXT } from '../NativePage'

export const UNAVAILABLE_MESSAGE = UNAVAILABLE_TEXT

export function Unavailable() {
  return <StateView state="not_found" message={UNAVAILABLE_TEXT} />
}
