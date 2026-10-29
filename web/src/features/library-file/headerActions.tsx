import { Button } from '@keboola/design'
import { AppLink, type PageHeaderProps } from '../../patterns'
import type { FilePage } from './types'

export const headerActions = (
  file: FilePage,
  onPreview: () => void,
): Pick<PageHeaderProps, 'primaryAction' | 'secondaryAction'> => ({
  primaryAction: (
    <Button type="button" onClick={onPreview}>
      Preview
    </Button>
  ),
  secondaryAction: file.download_href ? (
    <Button asChild variant="secondary">
      <AppLink href={file.download_href} download={file.filename}>
        {file.download_label}
      </AppLink>
    </Button>
  ) : undefined,
})
