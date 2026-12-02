import { DisplayMenu } from '../../patterns'
import {
  DEFAULT_SIMPLE_DISPLAY,
  SIMPLE_FIELDS,
  SIMPLE_ORDERINGS,
  shownFields,
  simpleDisplayChanged,
  withShownFields,
  type SimpleDisplay,
  type SimpleOrder,
} from './simpleDisplay'

export function SimpleDisplayMenu({
  value,
  onChange,
  topicsOn,
}: {
  value: SimpleDisplay
  onChange: (next: SimpleDisplay) => void
  topicsOn: boolean
}) {
  const fields = topicsOn ? SIMPLE_FIELDS : SIMPLE_FIELDS.filter((f) => f.key === 'preview')
  return (
    <DisplayMenu
      compact
      ordering={{
        items: SIMPLE_ORDERINGS,
        value: value.order,
        onChange: (order) => onChange({ ...value, order: order as SimpleOrder }),
      }}
      fields={{
        label: 'Show',
        items: fields,
        shown: shownFields(value).filter((key) => fields.some((f) => f.key === key)),
        onChange: (shown) =>
          onChange(
            withShownFields(value, [
              ...shown,
              ...(topicsOn ? [] : shownFields(value).filter((key) => key !== 'preview')),
            ]),
          ),
      }}
      changed={simpleDisplayChanged(value)}
      onReset={() => onChange(DEFAULT_SIMPLE_DISPLAY)}
    />
  )
}
