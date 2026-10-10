import type { Meta, StoryObj } from '@storybook/react-vite'
import { Button, ButtonInline } from '@keboola/design'
import {
  ArrowUpDown,
  EllipsisIcon,
  Download,
  Pencil,
  Plus,
  Share2,
  SlidersHorizontal,
  X,
} from '@keboola/design/icons'
import type { CSSProperties, ReactNode } from 'react'
import { fn } from 'storybook/test'
import { BulkBar } from './BulkBar'
import { DialogShell } from './DialogShell'
import { PageHeader } from './PageHeader'
import { PrimaryActionButton } from './IndexPage'
import { RowActions } from './RowActions'
import { StateView } from './StateView'
import { ToolbarButton } from './ToolbarButton'

const meta = {
  title: 'Foundations/Buttons',
  parameters: { layout: 'padded', sheet: true },
} satisfies Meta

export default meta
type Story = StoryObj<typeof meta>

const VARIANTS = [
  {
    variant: 'primary',
    count: '77',
    role: 'The one main action on a page, in a dialog or on a row.',
  },
  {
    variant: 'outline',
    count: '130',
    role: 'Everything else that is visible: header secondary, row actions, Cancel, settings cards.',
  },
  {
    variant: 'invisible',
    count: '51',
    role: 'Quiet controls: list toolbar (Filter, Display), panel close, icon buttons.',
  },
  {
    variant: 'secondary',
    count: '14',
    role: 'No role yet. Only used in one-off feature code (invite panel, MCP catalog, connection card).',
  },
  {
    variant: 'inline',
    count: '12',
    role: 'Text-like action next to other controls: Clear in the selection bar, Undo.',
  },
  {
    variant: 'danger',
    count: '8',
    role: 'Confirming something destructive: confirm dialog, danger zone row, selection bar Delete.',
  },
] as const

const SIZES = ['small', 'medium', 'large'] as const

// Story-only layout. The page itself never ships these styles.
const cell: CSSProperties = { padding: '12px 16px 12px 0', verticalAlign: 'middle' }
const head: CSSProperties = {
  ...cell,
  fontSize: 12,
  color: 'var(--ds-text-muted)',
  fontWeight: 500,
}
const caption: CSSProperties = { fontSize: 13, color: 'var(--ds-text-muted)', margin: '4px 0 0' }

function Section({
  title,
  note,
  children,
}: {
  title: string
  note?: ReactNode
  children: ReactNode
}) {
  return (
    <section style={{ marginBottom: 48 }}>
      <h2 style={{ fontSize: 18, fontWeight: 600, margin: '0 0 4px' }}>{title}</h2>
      {note && <p style={{ ...caption, margin: '0 0 16px', maxWidth: 720 }}>{note}</p>}
      {children}
    </section>
  )
}

function Spot({
  name,
  uses,
  setBy,
  rule,
  children,
  stage,
}: {
  name: string
  uses: string
  setBy: string
  rule: 'built in' | 'written rule' | 'no rule'
  children: ReactNode
  stage?: CSSProperties
}) {
  const ruleColor =
    rule === 'built in'
      ? 'var(--ds-accent-success-ink)'
      : rule === 'written rule'
        ? 'var(--ds-warn-ink)'
        : 'var(--ds-accent-danger-ink)'
  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'minmax(220px, 280px) 1fr',
        gap: 24,
        padding: '20px 0',
        borderTop: '1px solid var(--ds-border)',
      }}
    >
      <div>
        <div style={{ fontWeight: 600 }}>{name}</div>
        <p style={caption}>{uses}</p>
        <p style={caption}>Set by: {setBy}</p>
        <p style={{ ...caption, color: ruleColor, fontWeight: 500 }}>
          {rule === 'built in'
            ? 'Built into the component'
            : rule === 'written rule'
              ? 'Written rule, features pick the buttons'
              : 'No rule, features pick anything'}
        </p>
      </div>
      <div style={{ minWidth: 0, ...stage }}>{children}</div>
    </div>
  )
}

function Row({ children }: { children: ReactNode }) {
  return (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
      {children}
    </div>
  )
}

/** Contains a `position: fixed` pattern (dialog, selection bar) inside the story. */
function Contained({ height, children }: { height: number; children: ReactNode }) {
  return (
    <div
      style={{
        position: 'relative',
        height,
        transform: 'translateZ(0)',
        overflow: 'hidden',
        borderRadius: 12,
        background: 'var(--ds-surface-sunken)',
      }}
    >
      {children}
    </div>
  )
}

export const Styles: Story = {
  name: 'Styles and sizes',
  render: () => (
    <div>
      <Section
        title="Button styles"
        note="Every style @keboola/design 11.9 offers, with Agnes brand colours. Switch the theme in the toolbar to see paper, blue, navy and dark. Counts are uses across the React app today."
      >
        <table style={{ borderCollapse: 'collapse', width: '100%' }}>
          <thead>
            <tr>
              <th style={head}>Style</th>
              {SIZES.map((s) => (
                <th key={s} style={head}>
                  {s}
                </th>
              ))}
              <th style={head}>Icon only</th>
              <th style={head}>Disabled</th>
              <th style={head}>Loading</th>
              <th style={{ ...head, width: '30%' }}>Used for today</th>
            </tr>
          </thead>
          <tbody>
            {VARIANTS.map(({ variant, count, role }) => (
              <tr key={variant} style={{ borderTop: '1px solid var(--ds-border)' }}>
                <td style={cell}>
                  <code>{variant}</code>
                  <div style={caption}>{count} uses</div>
                </td>
                {SIZES.map((size) => (
                  <td key={size} style={cell}>
                    <Button type="button" variant={variant} size={size}>
                      Save changes
                    </Button>
                  </td>
                ))}
                <td style={cell}>
                  <Button type="button" variant={variant} size="icon" aria-label="Edit">
                    <Pencil aria-hidden size={16} />
                  </Button>
                </td>
                <td style={cell}>
                  <Button type="button" variant={variant} disabled>
                    Save changes
                  </Button>
                </td>
                <td style={cell}>
                  <Button type="button" variant={variant} isLoading>
                    Save changes
                  </Button>
                </td>
                <td style={{ ...cell, fontSize: 13 }}>{role}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Section>

      <Section
        title="With an icon"
        note="Icon before the label, 16px. Used for Download, Share and the New ▾ chevron."
      >
        <Row>
          <Button type="button" variant="primary">
            <Plus aria-hidden size={16} />
            New report
          </Button>
          <Button type="button" variant="outline">
            <Share2 aria-hidden size={16} />
            Share
          </Button>
          <Button type="button" variant="outline">
            <Download aria-hidden size={16} />
            Download
          </Button>
          <Button type="button" variant="invisible" size="small">
            <SlidersHorizontal aria-hidden size={16} />
            Filter
          </Button>
        </Row>
      </Section>

      <Section
        title="Text buttons (ButtonInline)"
        note="Reads like a link but runs an action. 41 uses. Used in notes, Reset in the Display menu, and inline in prose."
      >
        <Row>
          <ButtonInline color="link">Show all</ButtonInline>
          <ButtonInline color="muted">Reset</ButtonInline>
          <ButtonInline color="dark">Edit</ButtonInline>
          <ButtonInline color="danger">Remove</ButtonInline>
        </Row>
      </Section>

      <Section
        title="What Agnes controls and what it doesn't"
        note="Colours (primary, border, danger, focus ring) and the 10px corner come from the brand files in app/brand_assets. Height (32/36/40px), padding, font weight and what each style looks like are fixed in @keboola/design. Changing those means a design-system release."
      >
        {null}
      </Section>
    </div>
  ),
}

export const WhereUsed: Story = {
  name: 'Where each button goes',
  render: () => (
    <div>
      <Section
        title="Where each button goes"
        note="Each spot below renders the real Agnes component, so what you see is what ships. Green means the component picks the style itself, amber means the rule is written down but feature code chooses, red means there's no rule."
      >
        <Spot
          name="Page header"
          uses="At most one secondary (outline), then the primary, then ⋯ (outline icon)."
          setBy="PageHeader, PrimaryActionButton, OverflowMenu"
          rule="written rule"
        >
          <PageHeader
            eyebrow="Data package"
            title="Sales orders"
            secondaryAction={
              <Button type="button" variant="outline">
                Share
              </Button>
            }
            primaryAction={<PrimaryActionButton action={{ label: 'Add tables', onClick: fn() }} />}
            menu={[
              { label: 'Rename', onSelect: fn() },
              { label: 'Archive package', danger: true, onSelect: fn() },
            ]}
          />
        </Spot>

        <Spot
          name="Page header with several create options"
          uses="One primary New ▾ instead of several primaries."
          setBy="PrimaryActionButton with a menu"
          rule="built in"
        >
          <Row>
            <PrimaryActionButton
              action={{
                label: 'New',
                menu: [
                  { label: 'Data package', onClick: fn() },
                  { label: 'Memory domain', onClick: fn() },
                ],
              }}
            />
          </Row>
        </Spot>

        <Spot
          name="List toolbar"
          uses="Quiet invisible small buttons. Turn primary-coloured when a filter is applied. Never an action."
          setBy="ToolbarButton"
          rule="built in"
        >
          <Row>
            <ToolbarButton icon={<SlidersHorizontal aria-hidden size={16} />}>Filter</ToolbarButton>
            <ToolbarButton icon={<SlidersHorizontal aria-hidden size={16} />} count={2} active>
              Filter
            </ToolbarButton>
            <ToolbarButton icon={<ArrowUpDown aria-hidden size={16} />}>Display</ToolbarButton>
          </Row>
        </Spot>

        <Spot
          name="Table row actions"
          uses="Small. Neutral is outline, the main one primary, destructive danger."
          setBy="RowActions"
          rule="built in"
        >
          <RowActions
            actions={[
              { label: 'Open', href: '#sales-orders', tone: 'primary' },
              { label: 'Edit', onClick: fn() },
              { label: 'Revoke', tone: 'danger', onClick: fn() },
            ]}
          />
        </Spot>

        <Spot
          name="Selection bar"
          uses="Small outline actions, danger for destructive ones, Clear as inline."
          setBy="BulkBar"
          rule="built in"
        >
          <Contained height={88}>
            <BulkBar
              count={3}
              label="Actions for selected chats"
              onClear={fn()}
              actions={[
                { label: 'Pin', onClick: fn() },
                { label: 'Archive', onClick: fn() },
                { label: 'Delete', tone: 'danger', onClick: fn() },
              ]}
            />
          </Contained>
        </Spot>

        <Spot
          name="Confirm dialog"
          uses="Cancel is outline, Confirm is danger (or primary when nothing is lost)."
          setBy="ConfirmAction"
          rule="built in"
        >
          <Contained height={240}>
            <DialogShell
              open
              title="Revoke token?"
              initialFocusId="buttons-story-confirm"
              body="Jobs using the ci token stop working right away."
              onDismiss={fn()}
              actions={
                <>
                  <Button type="button" variant="outline">
                    Cancel
                  </Button>
                  <Button type="button" variant="danger">
                    Revoke token
                  </Button>
                </>
              }
            >
              <span id="buttons-story-confirm" tabIndex={-1} />
            </DialogShell>
          </Contained>
        </Spot>

        <Spot
          name="Other dialogs"
          uses="Whatever the feature passes. Most use outline Cancel + primary, but nothing checks it."
          setBy="DialogShell (free actions slot)"
          rule="no rule"
        >
          <Contained height={240}>
            <DialogShell
              open
              title="Rename package"
              initialFocusId="buttons-story-rename"
              body="The new name shows everywhere the package is granted."
              onDismiss={fn()}
              actions={
                <>
                  <Button type="button" variant="outline">
                    Cancel
                  </Button>
                  <Button type="button" variant="primary">
                    Rename
                  </Button>
                </>
              }
            >
              <span id="buttons-story-rename" tabIndex={-1} />
            </DialogShell>
          </Contained>
        </Spot>

        <Spot
          name="Empty state"
          uses="Whatever the feature passes. Usually outline or primary, medium or small."
          setBy="StateView (free action slot)"
          rule="no rule"
        >
          <StateView
            state="empty"
            message="No tables in this package yet."
            action={
              <Button type="button" variant="outline" size="small">
                Add tables
              </Button>
            }
          />
        </Spot>

        <Spot
          name="Form footer"
          uses="Save is primary (form submit). Test connection is outline beside it."
          setBy="FormPage"
          rule="built in"
        >
          <Row>
            <Button type="button" variant="outline">
              Test connection
            </Button>
            <Button type="submit" variant="primary">
              Save
            </Button>
          </Row>
        </Spot>

        <Spot
          name="Danger zone row"
          uses="Medium danger button at the end of its explanation row."
          setBy="FormPage danger zone"
          rule="built in"
        >
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              gap: 16,
              alignItems: 'center',
            }}
          >
            <div>
              <strong>Reset settings</strong>
              <p style={caption}>Every setting goes back to the instance default.</p>
            </div>
            <Button type="button" variant="danger">
              Reset settings
            </Button>
          </div>
        </Spot>

        <Spot
          name="Settings cards"
          uses="Small outline for Edit / Discard, primary for Save, inline for Undo."
          setBy="SettingsArea, settingsParts"
          rule="written rule"
        >
          <Row>
            <Button type="button" variant="outline" size="small">
              Discard
            </Button>
            <Button type="button" variant="primary" size="small">
              Save
            </Button>
            <Button type="button" variant="inline" size="small">
              Undo
            </Button>
          </Row>
        </Spot>

        <Spot
          name="Side panel close"
          uses="Invisible icon button, small."
          setBy="SidePanel"
          rule="built in"
        >
          <Button type="button" variant="invisible" size="icon-sm" aria-label="Close">
            <X aria-hidden size={16} />
          </Button>
        </Spot>

        <Spot
          name="Feature code using secondary"
          uses="Primary-tinted fill. Appears in the invite panel, MCP catalog and connection card. No shared component uses it."
          setBy="Feature code"
          rule="no rule"
        >
          <Row>
            <Button type="button" variant="secondary" size="small">
              Copy invite link
            </Button>
            <Button type="button" variant="secondary" size="small">
              Add to catalog
            </Button>
          </Row>
        </Spot>
      </Section>
    </div>
  ),
}

type Neutral = 'outline' | 'secondary'

function Card({ children }: { children: ReactNode }) {
  return (
    <div
      style={{
        background: 'var(--ds-surface)',
        borderRadius: 16,
        padding: 20,
        boxShadow: '0 8px 24px rgb(15 23 42 / 0.12)',
        maxWidth: 400,
      }}
    >
      {children}
    </div>
  )
}

function Spots({ v }: { v: Neutral }) {
  const end: CSSProperties = { display: 'flex', gap: 8, justifyContent: 'flex-end' }
  return (
    <div style={{ display: 'grid', gap: 32 }}>
      <div>
        <p style={caption}>Page header</p>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <div>
            <div style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>Data package</div>
            <div style={{ fontSize: 24, fontWeight: 600 }}>Sales orders</div>
          </div>
          <Row>
            <Button type="button" variant={v}>
              Share
            </Button>
            <Button type="button">Add tables</Button>
            <Button type="button" variant={v} size="icon" aria-label="More actions">
              <EllipsisIcon aria-hidden size={16} />
            </Button>
          </Row>
        </div>
      </div>
      <div>
        <p style={caption}>Table rows</p>
        {['Revenue by region', 'Churn deep dive', 'Q3 forecast'].map((name) => (
          <div
            key={name}
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              padding: '8px 0',
              borderBottom: '1px solid var(--ds-border)',
            }}
          >
            <span>{name}</span>
            <Row>
              <Button type="button" size="small">
                Open
              </Button>
              <Button type="button" size="small" variant={v}>
                Edit
              </Button>
              <Button type="button" size="small" variant="danger">
                Revoke
              </Button>
            </Row>
          </div>
        ))}
      </div>
      <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap' }}>
        <div>
          <p style={caption}>Confirm dialog</p>
          <Card>
            <div style={{ fontWeight: 600, marginBottom: 4 }}>Revoke token?</div>
            <p style={{ ...caption, margin: '0 0 16px' }}>Jobs using the ci token stop working.</p>
            <div style={end}>
              <Button type="button" variant={v}>
                Cancel
              </Button>
              <Button type="button" variant="danger">
                Revoke token
              </Button>
            </div>
          </Card>
        </div>
        <div>
          <p style={caption}>Dialog</p>
          <Card>
            <div style={{ fontWeight: 600, marginBottom: 4 }}>Rename package</div>
            <p style={{ ...caption, margin: '0 0 16px' }}>The new name shows everywhere.</p>
            <div style={end}>
              <Button type="button" variant={v}>
                Cancel
              </Button>
              <Button type="button">Rename</Button>
            </div>
          </Card>
        </div>
      </div>
      <div>
        <p style={caption}>Form footer and settings card</p>
        <Row>
          <Button type="button" variant={v}>
            Test connection
          </Button>
          <Button type="button">Save</Button>
          <span style={{ width: 32 }} />
          <Button type="button" size="small" variant={v}>
            Discard
          </Button>
          <Button type="button" size="small">
            Save
          </Button>
        </Row>
      </div>
      <div>
        <p style={caption}>Selection bar and empty state</p>
        <Row>
          <span style={{ fontWeight: 600 }}>3 selected</span>
          <Button type="button" size="small" variant={v}>
            Pin
          </Button>
          <Button type="button" size="small" variant={v}>
            Archive
          </Button>
          <Button type="button" size="small" variant="danger">
            Delete
          </Button>
          <span style={{ width: 32 }} />
          <Button type="button" size="small" variant={v}>
            Add tables
          </Button>
        </Row>
      </div>
    </div>
  )
}

export const OutlineVsSecondary: Story = {
  name: 'Outline vs secondary',
  render: () => (
    <Section
      title="Outline vs secondary"
      note="The same screens twice. Left is today: every non-main button is outline. Right swaps them all for secondary. Primary and danger stay as they are."
    >
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(480px, 1fr))',
          gap: 48,
        }}
      >
        <div>
          <h3 style={{ fontSize: 15, fontWeight: 600, margin: '0 0 16px' }}>Today: outline</h3>
          <Spots v="outline" />
        </div>
        <div>
          <h3 style={{ fontSize: 15, fontWeight: 600, margin: '0 0 16px' }}>Swapped: secondary</h3>
          <Spots v="secondary" />
        </div>
      </div>
    </Section>
  ),
}

const CLASSIC = [
  { cls: 'btn btn-primary', react: 'primary', count: '76 macro + 59 hand-written' },
  { cls: 'btn btn-secondary', react: 'outline', count: '108 macro + 148 hand-written' },
  { cls: 'btn btn-ghost', react: 'invisible', count: '10 macro' },
  { cls: 'btn btn-danger', react: 'danger', count: '20 macro + 11 hand-written' },
] as const

export const Classic: Story = {
  name: 'Classic (Jinja) pages',
  render: () => (
    <Section
      title="Classic pages next to React"
      note="Pages not yet moved to React use their own .btn classes from style-custom.css. Several pages (marketplace detail, install, home, chat) restyle them further in their own CSS, so live pages can look different from this row."
    >
      <table style={{ borderCollapse: 'collapse', width: '100%' }}>
        <thead>
          <tr>
            <th style={head}>Classic class</th>
            <th style={head}>Classic</th>
            <th style={head}>Classic small</th>
            <th style={head}>React equivalent</th>
            <th style={head}>Uses</th>
          </tr>
        </thead>
        <tbody>
          {CLASSIC.map(({ cls, react, count }) => (
            <tr key={cls} style={{ borderTop: '1px solid var(--ds-border)' }}>
              <td style={cell}>
                <code>.{cls.split(' ')[1]}</code>
              </td>
              <td style={cell}>
                <button type="button" className={cls}>
                  Save changes
                </button>
              </td>
              <td style={cell}>
                <button type="button" className={`${cls} btn-sm`}>
                  Save changes
                </button>
              </td>
              <td style={cell}>
                <Button type="button" variant={react}>
                  Save changes
                </Button>
              </td>
              <td style={{ ...cell, fontSize: 13 }}>{count}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Section>
  ),
}
