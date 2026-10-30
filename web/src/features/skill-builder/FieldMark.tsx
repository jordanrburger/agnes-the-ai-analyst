export function FieldMark({ required }: { required: boolean }) {
  return (
    <span className="tw:text-xs tw:font-semibold tw:tracking-wide tw:text-muted-foreground tw:uppercase">
      {required ? 'required' : 'optional'}
    </span>
  )
}
