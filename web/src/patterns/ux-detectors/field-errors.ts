export const SCANNED = ['routes', 'features']
export const FILES = /\.tsx$/
export const PRINCIPLE = 'field-errors-at-the-field'
export const FIELD = /<(TextInput|TextField|PasswordInput|NumberField|NumberInput|Textarea)\b/g
export const SENDS = /\buseMutation\b|\.mutate\(|\bmutateAsync\(/
export const PLACES = /\b(placeErrors|FormPage|useFormSections)\b/

export function unplacedForm(source: string): boolean {
  return (source.match(FIELD)?.length ?? 0) >= 2 && SENDS.test(source) && !PLACES.test(source)
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return unplacedForm(source)
    ? [
        {
          line: 0,
          what: 'a form with several fields places no server error at its fields (placeErrors)',
        },
      ]
    : []
}
