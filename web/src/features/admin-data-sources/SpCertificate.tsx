import { ButtonInline } from '@keboola/design'
import { FactList, Note } from '../../patterns'
import { toast } from '../../patterns/toast'
import { downloadCertificate, type SpGeneratedCertificate } from './sharepoint'

const CERTIFICATE_NEXT =
  "Send it to the client's IT to upload to the app registration under Certificates & secrets. The private key stays in the server vault. The connection reads SharePoint once the certificate is uploaded and admin consent is granted."

const IDENTITY_LATER =
  'When IT sends back the tenant ID and client ID, open Connect SharePoint again, pick this connection under Continue an existing connection and enter them.'

export function saveCertificate(filename: string, pem: string, announce = true): void {
  downloadCertificate(filename, pem)
  if (announce) toast.success(`Downloaded ${filename}.`)
}

function Thumbprint({ certificate }: { certificate: SpGeneratedCertificate }) {
  if (!certificate.thumbprint_sha1_hex) return null
  return (
    <FactList
      layout="properties"
      label="Certificate"
      facts={[{ label: 'Thumbprint', value: certificate.thumbprint_sha1_hex }]}
    />
  )
}

export function CertificateNote({
  certificate,
  identityLater = false,
}: {
  certificate: SpGeneratedCertificate
  identityLater?: boolean
}) {
  return (
    <>
      <Note
        tone="neutral"
        heading={`Downloaded ${certificate.filename}`}
        actions={[
          {
            label: 'Download again',
            onClick: () => saveCertificate(certificate.filename, certificate.certificate_pem),
          },
        ]}
      >
        {identityLater ? `${CERTIFICATE_NEXT} ${IDENTITY_LATER}` : CERTIFICATE_NEXT}
      </Note>
      <Thumbprint certificate={certificate} />
    </>
  )
}

export function CertificateLine({ certificate }: { certificate: SpGeneratedCertificate }) {
  return (
    <>
      <p>
        {`Downloaded ${certificate.filename}. ${CERTIFICATE_NEXT} The folder tree below loads once that is done.`}{' '}
        <ButtonInline
          onClick={() => saveCertificate(certificate.filename, certificate.certificate_pem)}
        >
          Download again
        </ButtonInline>
      </p>
      <Thumbprint certificate={certificate} />
    </>
  )
}
