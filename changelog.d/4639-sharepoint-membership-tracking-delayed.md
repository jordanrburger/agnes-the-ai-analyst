### Added

- SharePoint access (`document` read model): Membership Change Tracking now reports **delayed** when a directory read it was asked for has not finished within 5 minutes, or it has not read the directory for 15 minutes. The next 5-minute dispatch then marks every linked person's Membership Snapshot due once and queues the read again, so a change it missed still takes effect. The admin Notification *Membership Change Tracking needs attention on N connections* now counts delayed connections too and resolves itself once they are live (#4639).

### Changed

- SharePoint access: a successful `consent-check` of the directory delta feeds ends the one-hour backoff after a missing consent, so Membership Change Tracking is live again within seconds of the grant instead of up to an hour later (#4639).
