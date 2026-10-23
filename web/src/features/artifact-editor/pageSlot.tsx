import type { AnyExtension } from '@tiptap/core'
import { Button, Popover } from '@keboola/design'
import { SlidersHorizontal } from '@keboola/design/icons'
import { useEffect, type CSSProperties, type ReactNode } from 'react'
import { Segmented } from '../../patterns'
import { useNarrow } from '../../patterns/useNarrow'
import { usePointerOpen } from '../../patterns/triggerFocus'
import { toast } from '../../patterns/toast'
import { ensureFonts } from './pageFonts'
import { readPageSettings, writeFont, writeWidth } from './pageSettings'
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
    <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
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

  useEffect(() => {
    ensureFonts([heading, body])
  }, [heading, body])

  const apply = (next: string | null) => {
    if (next === null) {
      toast.error(
        'The page settings cannot be changed here because the document header is unusual.',
      )
      return
    }
    if (!context.setFrontMatter(next)) {
      toast.error('Your latest changes are not saved yet. Try again in a moment.')
    }
  }

  return (
    <Popover>
      <Popover.Trigger asChild>
        <Button
          type="button"
          variant="invisible"
          size={narrow ? 'icon-sm' : 'small'}
          aria-label={narrow ? 'Page settings' : undefined}
          {...focus.triggerProps}
        >
          <SlidersHorizontal aria-hidden size={16} />
          {narrow ? null : 'Page'}
        </Button>
      </Popover.Trigger>
      <Popover.Content
        align="end"
        collisionPadding={16}
        className="tw:w-80 tw:p-4"
        onCloseAutoFocus={focus.onCloseAutoFocus}
      >
        <div className="tw:flex tw:flex-col tw:gap-4">
          <Row id="page-heading-font" label="Heading font">
            <Segmented
              type="single"
              size="small"
              aria-labelledby="page-heading-font"
              value={settings.heading}
              onValueChange={(next) => {
                const choice = FONT_CHOICES.find((c) => c === next)
                if (choice) apply(writeFont(context.frontMatter, 'heading', choice))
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
                if (choice) apply(writeFont(context.frontMatter, 'body', choice))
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
                if (choice) apply(writeWidth(context.frontMatter, choice))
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
    '--agnes-heading-font': fontStack(heading),
    '--agnes-body-font': fontStack(body),
    fontFamily: 'var(--agnes-body-font)',
    fontSize: BODY_SIZE,
    lineHeight: BODY_LINE_HEIGHT,
  } as CSSProperties
}
