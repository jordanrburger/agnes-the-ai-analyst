import { Bot } from '@keboola/design/icons'
import { KeyHints, listKeyHints, StateView } from '../../patterns/StateView'

export function PickAgent() {
  return (
    <StateView
      state="empty"
      size="page"
      icon={<Bot aria-hidden />}
      title="Pick an agent"
      message="Its conversation with you opens here."
      hint={<KeyHints hints={listKeyHints.slice(0, 2)} />}
    />
  )
}
