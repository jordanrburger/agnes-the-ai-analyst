import { useFormSections, type FormValues } from '../../patterns/FormPage'
import { formFields, formValues } from '../workflows/formStart'

export default function RunCardFields({
  offerId,
  schema,
  onValuesChange,
}: {
  offerId: string
  schema: Record<string, unknown>
  onValuesChange: (values: FormValues) => void
}) {
  const forms = useFormSections()
  return (
    <>
      {forms.body(
        {
          id: 'run-card-form',
          title: 'Form',
          fields: formFields(schema),
          values: formValues(schema),
          hideSubmit: true,
          onValuesChange,
          onSubmit: async () => undefined,
        },
        offerId,
      )}
      {forms.guard}
    </>
  )
}
