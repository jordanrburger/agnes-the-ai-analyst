import type { AnyExtension } from '@tiptap/core'
import { Popover } from '@keboola/design'
import { SlidersHorizontal } from '@keboola/design/icons'
import { useEffect, type CSSProperties, type ReactNode } from 'react'
import { IconButton, Segmented } from '../../patterns'
import { useNarrow } from '../../patterns/useNarrow'
import { usePointerOpen } from '../../patterns/triggerFocus'
import { toast } from '../../patterns/toast'
import { DesignSystemRow, useDesignFonts } from './DesignSystemPicker'
import { useInheritedDesignSystem } from './pageDesignSystems'
import { DESIGN_BODY_VAR, DESIGN_HEADING_VAR, ensureFonts } from './pageFonts'
import {
  readDesignSystem,
  readPageSettings,
  writeDesignSystem,
  writeFont,
  writeWidth,
} from './pageSettings'
import type { EditorSlotContext } from './slots'
import {
  BODY_LINE_HEIGHT,
  BODY_SIZE,
  FONT_CHOICES,
  WIDTH_CHOICES,
  fontStack,
  widthValue,
  type FontChoice,
  type WidthChoice,
} from './typography'

const FONT_LABEL: Record<FontChoice, string> = { default: 'Default', serif: 'Serif', sans: 'Sans' }
const WIDTH_LABEL: Record<WidthChoice, string> = { normal: 'Normal', wide: 'Wide', full: 'Full' }

function Row({ id, label, children }: { id: string; label: string; children: ReactNode }) {
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-3">
      <span id={id} className="tw:text-sm" style={{ color: 'var(--ds-text-secondary)' }}>
        {label}
      </span>
      {children}
    </div>
  )
}

export function PageButton({ context }: { context: EditorSlotContext }): ReactNode {
  const focus = usePointerOpen()
  const narrow = useNarrow()
  const settings = readPageSettings(context.frontMatter)
  const { heading, body } = settings
  const design = readDesignSystem(context.frontMatter)
  useDesignFonts(design.kind === 'ref' ? design.ref : null)
  const inheritedRef = useInheritedDesignSystem(context.artifactId)

  useEffect(() => {
    ensureFonts([heading, body])
  }, [heading, body])

  const apply = (next: string | null, what: string) => {
    if (next === null) {
      toast.error(
        `${what} can't be changed because this document's header isn't in a format the editor can edit. Edit the header in Markdown, then try again.`,
      )
      return
    }
    if (!context.setFrontMatter(next)) {
      toast.error(`${what} is not saved yet. Try again in a moment.`)
    }
  }

  return (
    <Popover>
      <Popover.Trigger asChild>
        <IconButton
          label="Page settings"
          variant="invisible"
          size={narrow ? 'icon-sm' : 'small'}
          {...focus.triggerProps}
        >
          <SlidersHorizontal aria-hidden size={16} />
          {narrow ? null : 'Page settings'}
        </IconButton>
      </Popover.Trigger>
      <Popover.Content
        align="end"
        collisionPadding={16}
        className="tw:w-80 tw:p-4"
        style={{ maxWidth: 'calc(100vw - 2rem)' }}
        onCloseAutoFocus={focus.onCloseAutoFocus}
      >
        <div className="tw:flex tw:flex-col tw:gap-4">
          <DesignSystemRow
            frontMatter={context.frontMatter}
            artifactId={context.artifactId}
            onChange={(choice) =>
              apply(
                writeDesignSystem(context.frontMatter, choice, inheritedRef !== null),
                'The design system',
              )
            }
          />
          <Row id="page-heading-font" label="Heading font">
            <Segmented
              type="single"
              size="small"
              aria-labelledby="page-heading-font"
              value={settings.heading}
              onValueChange={(next) => {
                const choice = FONT_CHOICES.find((c) => c === next)
                if (choice)
                  apply(writeFont(context.frontMatter, 'heading', choice), 'The heading font')
              }}
            >
              {FONT_CHOICES.map((choice) => (
                <Segmented.Item key={choice} value={choice}>
                  {FONT_LABEL[choice]}
                </Segmented.Item>
              ))}
            </Segmented>
          </Row>
          <Row id="page-body-font" label="Body font">
            <Segmented
              type="single"
              size="small"
              aria-labelledby="page-body-font"
              value={settings.body}
              onValueChange={(next) => {
                const choice = FONT_CHOICES.find((c) => c === next)
                if (choice) apply(writeFont(context.frontMatter, 'body', choice), 'The body font')
              }}
            >
              {FONT_CHOICES.map((choice) => (
                <Segmented.Item key={choice} value={choice}>
                  {FONT_LABEL[choice]}
                </Segmented.Item>
              ))}
            </Segmented>
          </Row>
          <Row id="page-width" label="Width">
            <Segmented
              type="single"
              size="small"
              aria-labelledby="page-width"
              value={settings.width}
              onValueChange={(next) => {
                const choice = WIDTH_CHOICES.find((c) => c === next)
                if (choice) apply(writeWidth(context.frontMatter, choice), 'The page width')
              }}
            >
              {WIDTH_CHOICES.map((choice) => (
                <Segmented.Item key={choice} value={choice}>
                  {WIDTH_LABEL[choice]}
                </Segmented.Item>
              ))}
            </Segmented>
          </Row>
        </div>
      </Popover.Content>
    </Popover>
  )
}

export function pageExtensions(): AnyExtension[] {
  return []
}

export function surfaceStyle(frontMatter: string): CSSProperties {
  const { width } = readPageSettings(frontMatter)
  return {
    position: 'relative',
    boxSizing: 'content-box',
    maxWidth: widthValue(width),
    margin: '0 auto',
    padding: '24px 16px 96px',
  }
}

export function contentStyle(frontMatter: string): CSSProperties {
  const { heading, body } = readPageSettings(frontMatter)
  return {
    '--agnes-heading-font':
      heading === 'default'
        ? `var(${DESIGN_HEADING_VAR}, ${fontStack(heading)})`
        : fontStack(heading),
    '--agnes-body-font':
      body === 'default' ? `var(${DESIGN_BODY_VAR}, ${fontStack(body)})` : fontStack(body),
    fontFamily: 'var(--agnes-body-font)',
    fontSize: BODY_SIZE,
    lineHeight: BODY_LINE_HEIGHT,
  } as CSSProperties
}
