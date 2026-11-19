### Added
- **Okta groups can be given access before anyone from them signs in.** With
  the `okta_groups_upfront` switch on (off by default), the Okta group source
  in group mode creates every group its prefix finds as soon as it lists them,
  with no members yet, so an admin or a release script can grant access to a
  new Okta group on an instance its members have not used. Members join on
  their next group sync as before; nothing is deleted. Turn it on in
  [Instance settings](/admin/server-config).
