import { CopyValue, Note, type NoteItem } from '../../patterns'
import { toast } from '../../patterns/toast'
import { downloadCertificate, type SpGeneratedCertificate } from './sharepoint'

const CERTIFICATE_NEXT =
  "Send the .cer file to the client's IT to upload to the app registration under Certificates & secrets. The private key stays in the server vault. The connection reads SharePoint once the certificate is uploaded and admin consent is granted."

const IDENTITY_LATER =
  'When IT sends back the tenant ID and client ID, open Connect SharePoint again, pick this connection under Continue an existing connection and enter them.'

export const downloadCertificateAction = (filename: string, pem: string) => ({
  label: 'Download certificate',
  onClick: () => {
    downloadCertificate(filename, pem)
    toast.success(`Downloaded ${filename}.`)
  },
})

export function certificateItem(certificate: SpGeneratedCertificate): NoteItem {
  return {
    id: 'certificate',
    tone: 'neutral',
    title: 'Certificate created',
    detail: CERTIFICATE_NEXT,
    action: downloadCertificateAction(certificate.filename, certificate.certificate_pem),
  }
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
        heading={certificate.replaced ? 'New certificate created' : 'Certificate created'}
        actions={[downloadCertificateAction(certificate.filename, certificate.certificate_pem)]}
      >
        {identityLater ? `${CERTIFICATE_NEXT} ${IDENTITY_LATER}` : CERTIFICATE_NEXT}
      </Note>
      {certificate.thumbprint_sha1_hex && (
        <CopyValue label="Thumbprint" value={certificate.thumbprint_sha1_hex} />
      )}
    </>
  )
}
