import { Button, DropdownMenu } from '@keboola/design'
import { ChevronDown, Plus } from '@keboola/design/icons'
import { NEW_ARTIFACT_PATH } from './api'

export function NewMenu({ onDesignSystem }: { onDesignSystem: () => void }) {
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="primary" size="small">
          <Plus aria-hidden size={16} />
          New
          <ChevronDown aria-hidden size={16} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        <DropdownMenu.Item asChild>
          <a href={NEW_ARTIFACT_PATH}>Artifact</a>
        </DropdownMenu.Item>
        <DropdownMenu.Item onSelect={onDesignSystem}>Design system</DropdownMenu.Item>
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
