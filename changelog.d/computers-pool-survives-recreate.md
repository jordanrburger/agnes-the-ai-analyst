### Fixed
- **Computers on a server with a dedicated Computers disk keep their files when
  the server is replaced.** The host now sets the pool up on that disk by itself
  and brings the computers back from it; a disk holding anything else is left
  untouched. A server that upgrades manually now sets Computers up too.
