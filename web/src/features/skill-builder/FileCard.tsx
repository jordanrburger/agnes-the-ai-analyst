import { Button } from '@keboola/design'
import { CodeBlock } from '../../patterns'
import { BuilderItem } from '../../patterns/BuilderShell'
import { DropZone } from './DropZone'

export function FileCard({
  name,
  meta,
  preview,
  onRemove,
  onReplace,
}: {
  name: string
  meta: string
  preview?: string
  onRemove: () => void
  onReplace: (file: File) => void
}) {
  return (
    <BuilderItem
      title={name}
      actions={
        <Button variant="danger" size="small" onClick={onRemove}>
          Remove
        </Button>
      }
    >
      <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{meta}</p>
      {preview && <CodeBlock code={preview} label={`The first lines of ${name}`} wrap />}
      <DropZone lead="Drop another file here to replace it" notes={[]} onFile={onReplace} />
    </BuilderItem>
  )
}
