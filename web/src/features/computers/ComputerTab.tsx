import { ButtonInline } from '@keboola/design'
import { AppLink } from '../../patterns'
import { ComputerDock } from './ComputerDock'
import type { ScreenFollow } from './ComputerScreen'
import type { Computer } from './model'

export function RunsOn({
  computer,
  changeable = true,
}: {
  computer: Computer
  changeable?: boolean
}) {
  return (
    <p>
      Runs on: <strong>{computer.name}</strong>
      {changeable ? (
        <>
          {' '}
          ·{' '}
          <ButtonInline variant="link-reverse" asChild>
            <AppLink href={`/computers?computer=${encodeURIComponent(computer.id)}`}>
              change
            </AppLink>
          </ButtonInline>
        </>
      ) : null}
    </p>
  )
}

export function ComputerTab({
  computer,
  changeable = true,
  follow,
}: {
  computer: Computer
  changeable?: boolean
  follow?: ScreenFollow
}) {
  return (
    <>
      <RunsOn computer={computer} changeable={changeable} />
      <ComputerDock computerId={computer.id} embedded follow={follow} />
    </>
  )
}
