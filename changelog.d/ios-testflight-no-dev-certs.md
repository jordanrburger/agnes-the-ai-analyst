### Internal
- The iOS TestFlight workflow archives without a certificate and signs only at
  export, so a run no longer uses up an Apple Development certificate. It
  checks the signed app's entitlements before the upload.
