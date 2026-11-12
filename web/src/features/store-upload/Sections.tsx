import { FormGroup, Label, RadioGroup, Select, TextInput, Textarea } from '@keboola/design'
import { AppLink, Note, StateView } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import type { GuardrailThresholds } from './api'
import { FileField } from './FileField'
import {
  TAGLINE_MAX,
  TITLE_MAX,
  TYPES,
  listingPath,
  type EntityType,
  type LintFinding,
} from './model'

const MB = 1024 * 1024
const ZIP = { 'application/zip': ['.zip', '.skill'] }
const PHOTO = { 'image/jpeg': ['.jpg', '.jpeg'], 'image/png': ['.png'], 'image/webp': ['.webp'] }
const DOCS = {
  'application/pdf': ['.pdf'],
  'text/markdown': ['.md', '.markdown'],
  'text/plain': ['.txt'],
}

export type ReadState =
  | { kind: 'idle' }
  | { kind: 'reading' }
  | { kind: 'read' }
  | { kind: 'error'; message: string }

export type LintState =
  | { kind: 'idle' }
  | { kind: 'running' }
  | { kind: 'done'; findings: LintFinding[] }
  | { kind: 'error'; message: string }

export interface PackageSectionProps {
  type: EntityType | null
  onType: (type: EntityType) => void
  file: File | null
  onFile: (file: File | null) => void
  read: ReadState
  onRead: () => void
  lint: LintState
  guardrails: GuardrailThresholds | undefined
  disabled: boolean
}

export function PackageSection({
  type,
  onType,
  file,
  onFile,
  read,
  onRead,
  lint,
  guardrails,
  disabled,
}: PackageSectionProps) {
  return (
    <BuilderSection
      number={1}
      title="Package"
      summary={read.kind === 'read' && file ? file.name : 'not read yet'}
    >
      {guardrails?.guardrails_enabled && !guardrails.llm_review_ready && (
        <Note tone="warn" heading="No AI review on this instance.">
          Uploads wait in the admin queue until an administrator reviews them by hand.
        </Note>
      )}
      <FormGroup>
        <Label id="store-new-type">What are you uploading?</Label>
        <RadioGroup<EntityType>
          variant="radio-block"
          orientation="vertical"
          aria-labelledby="store-new-type"
          value={type ?? undefined}
          disabled={disabled}
          onValueChange={onType}
        >
          {TYPES.map((option) => (
            <RadioGroup.Item
              key={option.value}
              value={option.value}
              description={option.description}
            >
              {option.label}
            </RadioGroup.Item>
          ))}
        </RadioGroup>
      </FormGroup>
      <FileField
        id="store-new-zip"
        label="ZIP archive"
        accept={ZIP}
        maxSize={50 * MB}
        files={file ? [file] : []}
        hint=".zip or .skill, up to 50 MB."
        disabled={disabled}
        onChange={(files) => onFile(files[0] ?? null)}
      />
      {guardrails && (
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          Descriptions need at least {guardrails.min_description_chars} characters and{' '}
          {guardrails.min_distinct_words} distinct words; bodies at least{' '}
          {guardrails.min_body_chars} characters.{' '}
          <AppLink href="/store/examples">See examples</AppLink>
        </p>
      )}
      {read.kind === 'reading' && <StateView state="loading" message="Reading the package" />}
      {read.kind === 'error' && (
        <Note tone="warn" action={{ label: 'Try again', onClick: onRead }}>
          {read.message}
        </Note>
      )}
      <LintNote lint={lint} />
    </BuilderSection>
  )
}

function LintNote({ lint }: { lint: LintState }) {
  if (lint.kind === 'idle') return null
  if (lint.kind === 'running')
    return <StateView state="loading" message="Running the skill linter" />
  if (lint.kind === 'error')
    return <Note tone="neutral">The advisory check could not run: {lint.message}</Note>
  if (lint.findings.length === 0)
    return <Note tone="neutral">No advisory findings — looks good.</Note>
  return (
    <BuilderItem title="Advisory findings">
      <ul className="tw:m-0 tw:flex tw:flex-col tw:gap-1 tw:pl-4 tw:text-sm">
        {lint.findings.map((finding, index) => (
          <li key={index}>
            <strong>{finding.severity}</strong> {finding.message}{' '}
            {finding.docUrl && <AppLink href={finding.docUrl}>Guideline →</AppLink>}
          </li>
        ))}
      </ul>
    </BuilderItem>
  )
}

export interface Details {
  title: string
  name: string
  tagline: string
  description: string
}

export interface DetailsSectionProps {
  details: Details
  onChange: (patch: Partial<Details>) => void
  owner: string
  minDescription: number | undefined
  disabled: boolean
}

export function DetailsSection({
  details,
  onChange,
  owner,
  minDescription,
  disabled,
}: DetailsSectionProps) {
  return (
    <BuilderSection number={2} title="Details" summary={details.title || 'Untitled'}>
      <FormGroup>
        <Label htmlFor="store-new-title">Title</Label>
        <TextInput
          id="store-new-title"
          value={details.title}
          maxLength={TITLE_MAX}
          disabled={disabled}
          onValueChange={(title) => onChange({ title })}
        />
        <FormGroup.Help>
          What people see in the marketplace, up to {TITLE_MAX} characters.
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="store-new-name">Name</Label>
        <TextInput
          id="store-new-name"
          value={details.name}
          disabled={disabled}
          onValueChange={(name) => onChange({ name })}
        />
        <FormGroup.Help>Address: {listingPath(details.name, owner)}</FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="store-new-tagline">Short description</Label>
        <TextInput
          id="store-new-tagline"
          value={details.tagline}
          maxLength={TAGLINE_MAX}
          disabled={disabled}
          onValueChange={(tagline) => onChange({ tagline })}
        />
        <FormGroup.Help>
          {details.tagline.length}/{TAGLINE_MAX} — optional, one line under the title.
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="store-new-description">Description</Label>
        <Textarea
          id="store-new-description"
          value={details.description}
          disabled={disabled}
          onValueChange={(description) => onChange({ description })}
        />
        <FormGroup.Help>
          {details.description.length} characters
          {minDescription ? ` — at least ${minDescription}` : ''}.
        </FormGroup.Help>
      </FormGroup>
    </BuilderSection>
  )
}

export interface Listing {
  category: string
  publisherKind: string
  videoUrl: string
  photo: File | null
  docs: File[]
}

export interface ListingSectionProps {
  listing: Listing
  onChange: (patch: Partial<Listing>) => void
  categories: string[] | undefined
  isAdmin: boolean
  disabled: boolean
}

const NO_CATEGORY = '__none__'

export function ListingSection({
  listing,
  onChange,
  categories,
  isAdmin,
  disabled,
}: ListingSectionProps) {
  return (
    <BuilderSection number={3} title="Listing" summary={listing.category || 'no category'}>
      <FormGroup>
        <Label htmlFor="store-new-category">Category</Label>
        <Select
          id="store-new-category"
          items={[
            { value: NO_CATEGORY, label: '(None)' },
            ...(categories ?? []).map((category) => ({ value: category, label: category })),
          ]}
          value={listing.category || NO_CATEGORY}
          disabled={disabled}
          onValueChange={(value) =>
            onChange({ category: value === NO_CATEGORY ? '' : (value ?? '') })
          }
        />
      </FormGroup>
      {isAdmin && (
        <FormGroup>
          <Label id="store-new-publisher">Publish as</Label>
          <RadioGroup<string>
            variant="radio-block"
            orientation="vertical"
            aria-labelledby="store-new-publisher"
            value={listing.publisherKind}
            disabled={disabled}
            onValueChange={(publisherKind) => onChange({ publisherKind })}
          >
            <RadioGroup.Item
              value="organization"
              description="Analysts see the Organization trust mark."
            >
              Your organization
            </RadioGroup.Item>
            <RadioGroup.Item value="user" description="Published under your own name.">
              You (Community)
            </RadioGroup.Item>
          </RadioGroup>
        </FormGroup>
      )}
      <FileField
        id="store-new-photo"
        label="Photo"
        accept={PHOTO}
        maxSize={5 * MB}
        files={listing.photo ? [listing.photo] : []}
        hint="Optional. JPG, PNG or WebP, up to 5 MB."
        disabled={disabled}
        onChange={(files) => onChange({ photo: files[0] ?? null })}
      />
      <FormGroup>
        <Label htmlFor="store-new-video">Video URL</Label>
        <TextInput
          id="store-new-video"
          value={listing.videoUrl}
          disabled={disabled}
          onValueChange={(videoUrl) => onChange({ videoUrl })}
        />
        <FormGroup.Help>Optional. A link to a walkthrough.</FormGroup.Help>
      </FormGroup>
      <FileField
        id="store-new-docs"
        label="Documents"
        accept={DOCS}
        maxSize={10 * MB}
        multiple
        files={listing.docs}
        hint="Optional. PDF, Markdown or text, up to 10 MB each."
        disabled={disabled}
        onChange={(docs) => onChange({ docs })}
      />
    </BuilderSection>
  )
}
