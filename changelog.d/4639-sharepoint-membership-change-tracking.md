### Added
- **Entra group changes reach SharePoint access within minutes (Membership Change Tracking, #4639).** In the
  `document` read model, Agnes reads the tenant's Microsoft Graph group and user change feeds every 5 minutes per
  SharePoint connection and renews the Membership Snapshot of each person affected 30 seconds later: added to or
  removed from an Entra or Microsoft 365 group (also through a nested group, as a member or an owner), a deleted
  or restored group, a disabled or deleted account. A change is applied within about 5.5 minutes instead of up
  to about 2 h 15 min. It needs the new Graph application permission `GroupMember.Read.All` on the SharePoint
  connection's app; without it tracking is off, snapshots follow their schedule as before, and it turns on by
  itself within an hour of the consent being granted. `access status` and the *Document permissions* panel show
  `membership_change_tracking` (`live` or `off`); `consent-check` gains `graph_group_delta` and
  `graph_user_delta`; while tracking is off on a connection, admins get one *Membership Change Tracking needs
  attention* notification. The `collection` read model is unchanged.
