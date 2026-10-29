import { Link, type Markdown } from '@keboola/design'
import type { ComponentProps } from 'react'
import { ImageAltText } from './ImageAltText'

type MarkdownComponents = NonNullable<ComponentProps<typeof Markdown>['components']>

export const TOOL_MARKDOWN_COMPONENTS: MarkdownComponents = {
  img: ImageAltText,
  a: Link,
}
