import { AppLink } from '../../patterns/AppLink'
import {
  Alert,
  Button,
  FileUpload,
  FormGroup,
  Label,
  Modal,
  Select,
  Tabs,
  TabsContent,
} from '@keboola/design'
import { Upload } from '@keboola/design/icons'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useContext, useEffect, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { startWriting } from '../artifact-editor/WorkingCopiesSection'
import { NEW_REPORT_PATH } from './api'
import type { DesignSystemRow } from './DesignSystems'
import { PageWordsContext } from './Menus'
import {
  clearNewArtifactDraft,
  contentSystemItems,
  createErrorMessage,
  designSystemItems,
  FILE_TYPE_ERROR,
  fileContentKey,
  NEW_ARTIFACT_KEYS,
  newArtifactApi,
  NONE,
  readNewArtifactDraft,
  visibilityItems,
  type CreatedArtifact,
  type NewArtifactBody,
  type Visibility,
} from './newArtifactApi'

type Mode = 'upload' | 'paste'

const MODES = [
  { value: 'upload', title: 'Upload file' },
  { value: 'paste', title: 'Paste Markdown' },
] as const

const ACCEPT = {
  'text/html': ['.html', '.htm'],
  'text/markdown': ['.md', '.markdown'],
}

export interface NewArtifactDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: ApiClient
  publicLinks?: boolean
  defaultVisibility?: Visibility
  onCreated?: (artifact: CreatedArtifact) => void
  webEditor?: boolean
  preset?: { contentSystem?: string; writingStyle?: string; designSystem?: string }
}

export function openCreatedArtifact(artifact: CreatedArtifact) {
  window.location.assign(`/artifacts/${encodeURIComponent(artifact.id)}`)
}

interface Choices {
  visibility: Visibility | null
  contentSystem: string
  writingStyle: string
  designSystem: string
}

export function NewArtifactDialog({
  open,
  onOpenChange,
  client,
  publicLinks = true,
  defaultVisibility = 'instance',
  onCreated = openCreatedArtifact,
  webEditor = false,
  preset,
}: NewArtifactDialogProps) {
  const [imported, setImported] = useState(false)
  const [starting, setStarting] = useState(false)
  const choosing = webEditor && !imported && !preset
  const [choices, setChoices] = useState<Choices>({
    visibility: null,
    contentSystem: NONE,
    writingStyle: NONE,
    designSystem: NONE,
  })
  const [appliedPreset, setAppliedPreset] = useState(preset)
  if (preset !== appliedPreset) {
    setAppliedPreset(preset)
    setChoices((prev) => ({
      ...prev,
      ...Object.fromEntries(Object.keys(appliedPreset ?? {}).map((key) => [key, NONE])),
      ...preset,
    }))
  }
  return (
    <Modal
      open={open}
      onOpenChange={(next) => {
        if (!next) setImported(false)
        onOpenChange(next)
      }}
    >
      <Modal.Content
        size="medium"
        data-agnes-spa-portal=""
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          document.getElementById('pub-new-drop')?.focus()
        }}
      >
        {choosing ? (
          <>
            <Modal.Header description="How do you want to start?">New artifact</Modal.Header>
            <Modal.Body>
              <div className="tw:flex tw:flex-col tw:gap-3">
                <Button
                  type="button"
                  variant="primary"
                  disabled={starting}
                  onClick={() => {
                    setStarting(true)
                    void startWriting(client).finally(() => setStarting(false))
                  }}
                >
                  Write it myself
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => window.location.assign(NEW_REPORT_PATH)}
                >
                  Create with Agnes
                </Button>
                <Button
                  type="button"
                  variant="invisible"
                  size="small"
                  onClick={() => setImported(true)}
                >
                  Import a file or paste Markdown
                </Button>
              </div>
            </Modal.Body>
          </>
        ) : (
          <NewArtifactForm
            client={client}
            publicLinks={publicLinks}
            choices={{
              ...choices,
              visibility: publicLinks ? (choices.visibility ?? defaultVisibility) : 'instance',
            }}
            onChoices={(patch) => setChoices((prev) => ({ ...prev, ...patch }))}
            onCancel={() => onOpenChange(false)}
            onCreated={onCreated}
          />
        )}
      </Modal.Content>
    </Modal>
  )
}

function NewArtifactForm({
  client,
  publicLinks,
  choices,
  onChoices,
  onCancel,
  onCreated,
}: {
  client: ApiClient
  publicLinks: boolean
  choices: Choices & { visibility: Visibility }
  onChoices: (patch: Partial<Choices>) => void
  onCancel: () => void
  onCreated: (artifact: CreatedArtifact) => void
}) {
  const api = newArtifactApi(client)
  const pages = useContext(PageWordsContext)
  const [draft] = useState(readNewArtifactDraft)
  const [mode, setMode] = useState<Mode>(draft ? 'paste' : 'upload')
  const [file, setFile] = useState<File | null>(null)
  const [markdown, setMarkdown] = useState(draft?.markdown ?? '')
  const [title, setTitle] = useState(draft?.title ?? '')
  useEffect(() => {
    if (draft) clearNewArtifactDraft()
  }, [draft])
  const [error, setError] = useState<string | null>(null)
  const [preparing, setPreparing] = useState(false)
  const preparingRef = useRef(false)

  const structures = useQuery({
    queryKey: NEW_ARTIFACT_KEYS.contentSystems('structure'),
    queryFn: () => api.contentSystems('structure'),
  })
  const styles = useQuery({
    queryKey: NEW_ARTIFACT_KEYS.contentSystems('style'),
    queryFn: () => api.contentSystems('style'),
  })
  const designSystems = useQuery({
    queryKey: NEW_ARTIFACT_KEYS.designSystems,
    queryFn: api.designSystems,
  })
  const designSystemRows: DesignSystemRow[] = designSystems.data?.data ?? []

  const create = useMutation({
    mutationFn: api.create,
    onSuccess: (artifact) => onCreated(artifact),
    onError: (err) => setError(createErrorMessage(err)),
  })

  const submit = async () => {
    if (preparingRef.current || create.isPending) return
    preparingRef.current = true
    setPreparing(true)
    try {
      await prepareAndCreate()
    } finally {
      preparingRef.current = false
      setPreparing(false)
    }
  }

  const prepareAndCreate = async () => {
    setError(null)
    const body: NewArtifactBody = {
      title: title.trim() || null,
      visibility: choices.visibility,
    }
    if (choices.designSystem !== NONE) body.design_system = choices.designSystem
    if (choices.contentSystem !== NONE) body.content_system = choices.contentSystem
    if (choices.writingStyle !== NONE) body.writing_style = choices.writingStyle
    if (mode === 'upload') {
      if (!file) return setError('Choose a file to upload.')
      const key = fileContentKey(file.name)
      if (!key) return setError(FILE_TYPE_ERROR)
      try {
        body[key] = await file.text()
      } catch (err) {
        return setError(
          `Could not read the file: ${err instanceof Error ? err.message : String(err)}`,
        )
      }
    } else {
      if (!markdown.trim()) return setError('Paste some Markdown, or switch to Upload file.')
      body.markdown = markdown
    }
    create.mutate(body)
  }

  return (
    <>
      <Modal.Header description="Upload an HTML or Markdown file, or paste Markdown directly.">
        {pages ? 'New page' : 'New artifact'}
      </Modal.Header>
      <Modal.Body>
        <div className="tw:flex tw:flex-col tw:gap-4">
          {error && <Alert variant="error">{error}</Alert>}
          <Tabs
            triggers={MODES}
            value={mode}
            onValueChange={(next) => {
              setMode(next)
              setError(null)
            }}
            aria-label="Content source"
          >
            <TabsContent value="upload">
              <FileUpload
                accept={ACCEPT}
                multiple={false}
                maxFiles={1}
                onFilesChange={(files) => {
                  setFile(files[0] ?? null)
                  setError(null)
                }}
                onFilesRejected={() => {
                  setFile(null)
                  setError(FILE_TYPE_ERROR)
                }}
                className="tw:flex tw:flex-col tw:gap-2"
              >
                <FileUpload.DropZone
                  id="pub-new-drop"
                  inputId="pub-new-file"
                  aria-label="File to publish"
                >
                  <Upload aria-hidden className="tw:size-8 tw:text-muted-foreground" />
                  <p className="tw:m-0 tw:text-sm">
                    <strong>Drop a file here</strong> or click to choose
                  </p>
                  <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
                    .html, .htm, .md or .markdown
                  </p>
                </FileUpload.DropZone>
                <FileUpload.FileList files={file ? [file] : []} onRemove={() => setFile(null)} />
              </FileUpload>
            </TabsContent>
            <TabsContent value="paste">
              <FormGroup>
                <Label htmlFor="pub-new-markdown">Markdown</Label>
                <FormGroup.Textarea
                  id="pub-new-markdown"
                  placeholder={'# Title\n\nContent…'}
                  minRows={8}
                  value={markdown}
                  onValueChange={setMarkdown}
                />
              </FormGroup>
            </TabsContent>
          </Tabs>
          <FormGroup>
            <Label htmlFor="pub-new-title-input">Title (optional)</Label>
            <FormGroup.TextInput
              id="pub-new-title-input"
              placeholder="Derived from the content when left blank"
              autoComplete="off"
              value={title}
              onValueChange={setTitle}
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor="pub-new-visibility">Who can open the link</Label>
            <Select
              id="pub-new-visibility"
              items={visibilityItems(publicLinks)}
              value={choices.visibility}
              onValueChange={(next) => onChoices({ visibility: next as Visibility })}
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor="pub-new-content-system">Document type</Label>
            <Select
              id="pub-new-content-system"
              items={contentSystemItems(structures.data ?? [])}
              value={choices.contentSystem}
              onValueChange={(next) => onChoices({ contentSystem: next })}
            />
            {structures.error && !structures.data ? (
              <Note
                tone="neutral"
                icon="danger"
                details={{ summary: 'Technical details', body: structures.error.message }}
                actions={[{ label: 'Retry', onClick: () => void structures.refetch() }]}
              >
                Could not load document types, so only None is listed.
              </Note>
            ) : null}
            <FormGroup.Help>
              The structure of the document: which sections it has and in what order. It does not
              change what you paste.
            </FormGroup.Help>
          </FormGroup>
          <FormGroup>
            <Label htmlFor="pub-new-writing-style">Writing style</Label>
            <Select
              id="pub-new-writing-style"
              items={contentSystemItems(styles.data ?? [])}
              value={choices.writingStyle}
              onValueChange={(next) => onChoices({ writingStyle: next })}
            />
            {styles.error && !styles.data ? (
              <Note
                tone="neutral"
                icon="danger"
                details={{ summary: 'Technical details', body: styles.error.message }}
                actions={[{ label: 'Retry', onClick: () => void styles.refetch() }]}
              >
                Could not load writing styles, so only None is listed.
              </Note>
            ) : null}
            <FormGroup.Help>
              How the text is written: sentence length and word choice. It does not change what you
              paste.
            </FormGroup.Help>
          </FormGroup>
          <FormGroup>
            <Label htmlFor="pub-new-design-system">Design system</Label>
            <Select
              id="pub-new-design-system"
              items={designSystemItems(designSystemRows)}
              value={choices.designSystem}
              onValueChange={(next) => onChoices({ designSystem: next })}
            />
            {designSystems.error && !designSystems.data ? (
              <Note
                tone="neutral"
                icon="danger"
                details={{ summary: 'Technical details', body: designSystems.error.message }}
                actions={[{ label: 'Retry', onClick: () => void designSystems.refetch() }]}
              >
                Could not load design systems, so only None is listed.
              </Note>
            ) : null}
            <FormGroup.Help>
              Manage them under <AppLink href="/artifacts?view=systems">Systems</AppLink>.
            </FormGroup.Help>
          </FormGroup>
        </div>
      </Modal.Body>
      <Modal.Footer>
        <Button type="button" variant="invisible" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          type="button"
          variant="primary"
          disabled={create.isPending || preparing}
          onClick={() => void submit()}
        >
          {create.isPending || preparing ? 'Publishing…' : 'Publish'}
        </Button>
      </Modal.Footer>
    </>
  )
}
