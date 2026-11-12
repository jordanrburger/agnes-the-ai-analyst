import { Button } from '@keboola/design'
import { Download } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { AppLink, type PageHeaderProps } from '../../patterns'
import type { FilePage } from './types'

export const headerActions = (
  file: FilePage,
  ask: ReactNode,
): Pick<PageHeaderProps, 'primaryAction' | 'secondaryAction'> => ({
  secondaryAction: ask ?? undefined,
  primaryAction: file.download_href ? (
    <Button asChild variant="secondary">
      <AppLink href={file.download_href} download={file.filename}>
        <Download aria-hidden className="tw:size-4" />
        {file.download_label}
      </AppLink>
    </Button>
  ) : undefined,
})
