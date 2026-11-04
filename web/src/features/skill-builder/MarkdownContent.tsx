import { FormGroup, Textarea } from '@keboola/design'
import { AppLink, Note } from '../../patterns'
import { Segmented } from '../../patterns/Segmented'
import { DropZone } from './DropZone'
import { HintedField } from './HintedField'
import { FieldProblem } from './FieldProblem'
import { problemText } from './problemText'
import { FileCard } from './FileCard'
import { MAX_MD_BYTES, bodyCount, filePreview, lineCount, type BodyMode } from './model'
import { TYPES } from './types'
import { fieldId, type SkillBuilder } from './useSkillBuilder'
import { formatBytes } from '../../patterns/numberFormat'

export function MarkdownContent({ builder }: { builder: SkillBuilder }) {
  const { type, draft, floors, problems, edit, setBodyMode, takeFile, askRemoveFile } = builder
  if (!type) return null
  const config = TYPES[type]
  const body = draft.body.trim()
  const source = draft.source_file
  const bodyWord = config.bodyLabel.toLowerCase()
  return (
    <>
      <Segmented
        type="single"
        size="small"
        aria-label={`How to provide the ${bodyWord}`}
        value={draft.source_mode}
        onValueChange={(value: string) => {
          if (value === 'write' || value === 'upload') setBodyMode(value satisfies BodyMode)
        }}
      >
        <Segmented.Item value="write">Write it here</Segmented.Item>
        <Segmented.Item value="upload">Upload a .md file</Segmented.Item>
      </Segmented>
      {draft.source_mode === 'upload' ? (
        source && body ? (
          <>
            <FileCard
              name={source.name}
              meta={`${formatBytes(source.size)} · ${lineCount(draft.body)}${source.edited ? ' · edited here' : ''}`}
              preview={filePreview(draft.body)}
              onRemove={askRemoveFile}
              onReplace={takeFile}
            />
            <Note
              tone="neutral"
              actions={[{ label: 'Edit as text', onClick: () => setBodyMode('write') }]}
            >
              This is the {bodyWord} that will be saved. Edit it as text to change it — your file on
              disk is left alone.
            </Note>
          </>
        ) : (
          <>
            <DropZone
              lead="Drop your .md file here"
              notes={[
                'A name / description frontmatter block fills in step 1 for you.',
                `.md, .markdown or .txt · up to ${formatBytes(MAX_MD_BYTES)}`,
              ]}
              onFile={takeFile}
            />
            {body && (
              <Note
                tone="neutral"
                actions={[{ label: 'Go back to writing', onClick: () => setBodyMode('write') }]}
              >
                Your {bodyWord} is still here — {body.length} characters, untouched. Choosing a file
                replaces it (you will be asked first).
              </Note>
            )}
            {type === 'skill' && (
              <Note tone="neutral">
                Supporting files beside SKILL.md? This builder takes the one Markdown file. Zip the
                whole folder and upload it on the{' '}
                <AppLink href="/store/new?type=skill">Upload to Store</AppLink> page as a Skill —
                the supporting files ship with it.
              </Note>
            )}
          </>
        )
      ) : (
        <>
          <FormGroup>
            <HintedField
              label={config.bodyLabel}
              required
              note={config.bodyNote ? `— ${config.bodyNote}` : undefined}
              hint={bodyCount(draft, floors)}
            >
              <Textarea
                id={fieldId('body')}
                minRows={14}
                className="tw:font-mono"
                value={draft.body}
                placeholder={config.bodyPlaceholder}
                state={problemText(problems, 'body') ? 'error' : undefined}
                onValueChange={(value) => edit('body', value)}
              />
            </HintedField>
            {source && (
              <FormGroup.Help>
                From {source.name}. Editing here does not touch the file on your computer.
              </FormGroup.Help>
            )}
          </FormGroup>
          <Note tone="neutral">
            Explain what it does, when to use it, and what inputs it expects. Under {floors.minBody}{' '}
            characters is refused at save.
          </Note>
        </>
      )}
      <FieldProblem problems={problems} field="body" />
    </>
  )
}
