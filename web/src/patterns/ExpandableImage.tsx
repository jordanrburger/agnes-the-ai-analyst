import { Modal } from '@keboola/design'
import type { CSSProperties } from 'react'
import './patterns.css'

export interface ExpandableImageProps {
  src: string
  alt: string
  title?: string
  className?: string
  style?: CSSProperties
}

export function ExpandableImage({ src, alt, title, className, style }: ExpandableImageProps) {
  const name = alt.trim() || 'image'
  return (
    <Modal>
      <Modal.Trigger asChild>
        <button
          type="button"
          className="expandable-image"
          aria-label={'View ' + name + ' at full size'}
        >
          <img src={src} alt={alt} title={title} className={className} style={style} />
        </button>
      </Modal.Trigger>
      <Modal.Content className="expandable-image__dialog" aria-describedby={undefined}>
        <Modal.Header>
          <span className="expandable-image__name" title={name}>
            {name}
          </span>
        </Modal.Header>
        <Modal.Body className="expandable-image__body">
          <img src={src} alt={alt} className="expandable-image__full" />
        </Modal.Body>
      </Modal.Content>
    </Modal>
  )
}
