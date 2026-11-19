import { Tooltip } from '@keboola/design'

export function PersonName({ name, email }: { name: string; email?: string }) {
  if (!email) return <>{name}</>
  return (
    <Tooltip tooltip={email} triggerAsChild={false} hintUnderline>
      {name}
    </Tooltip>
  )
}
