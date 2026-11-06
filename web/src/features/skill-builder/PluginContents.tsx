import { Badge, Button } from '@keboola/design'
import { Note } from '../../patterns'
import { BuilderItem } from '../../patterns/BuilderShell'
import { Segmented } from '../../patterns/Segmented'
import { DropZone } from './DropZone'
import { FieldProblem } from './FieldProblem'
import { FileCard } from './FileCard'
import { MAX_BUNDLE_BYTES, type PluginSource } from './model'
import { fieldId, type SkillBuilder } from './useSkillBuilder'
import { formatBytes } from '../../patterns/numberFormat'

export function PluginContents({ builder }: { builder: SkillBuilder }) {
  const { draft, bundle, problems, setPluginSource, takeFile, askRemoveFile } = builder
  const { removeComponent, setPickerOpen } = builder
  return (
    <>
      <Segmented
        type="single"
        size="small"
        aria-label="What this plugin carries"
        value={draft.plugin_source}
        onValueChange={(value: string) => {
          if (value === 'library' || value === 'upload')
            setPluginSource(value satisfies PluginSource)
        }}
      >
        <Segmented.Item value="library">Pick from the Library</Segmented.Item>
        <Segmented.Item value="upload">Upload a .zip</Segmented.Item>
      </Segmented>
      {draft.plugin_source === 'library' ? (
        <>
          {draft.components.length ? (
            draft.components.map((component) => (
              <BuilderItem
                key={component.id}
                title={
                  <>
                    {component.title || component.name || component.id}{' '}
                    <Badge variant="tag">
                      {component.type === 'agent' ? 'agent template' : 'skill'}
                    </Badge>
                  </>
                }
                actions={
                  <Button
                    variant="invisible"
                    size="small"
                    onClick={() => removeComponent(component.id)}
                  >
                    Remove
                  </Button>
                }
              >
                {component.description && (
                  <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                    {component.description}
                  </p>
                )}
              </BuilderItem>
            ))
          ) : (
            <Note tone="neutral" heading="Nothing in it yet.">
              Add the skills and agent templates this plugin should install. They stay where they
              are — this copies them into one bundle.
            </Note>
          )}
          <div>
            <Button
              id={fieldId('content')}
              variant="secondary"
              onClick={() => setPickerOpen('components')}
            >
              + Add from the Library
            </Button>
          </div>
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Each item you save to the Library already installs on its own — a plugin is for handing
            several over at once.
          </p>
        </>
      ) : (
        <>
          {bundle ? (
            <FileCard
              name={bundle.name}
              meta={`${formatBytes(bundle.size)} · ready to check`}
              onRemove={askRemoveFile}
              onReplace={takeFile}
            />
          ) : (
            <DropZone
              lead="Drop the plugin .zip here"
              notes={[`.zip · up to ${formatBytes(MAX_BUNDLE_BYTES)}`]}
              onFile={takeFile}
            />
          )}
          <Note tone="neutral">
            The archive must contain .claude-plugin/plugin.json. Run Check bundle before saving to
            see what is inside it.
          </Note>
        </>
      )}
      <FieldProblem problems={problems} field="bundle" />
    </>
  )
}
