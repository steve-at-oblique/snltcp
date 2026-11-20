# Assembled driver

Copy assembled SNLTCP driver binaries here for publication to GitHub.
This directory is tracked.

- `snltcp100`: 1.0.0 release binary, assembled with vasm in 68000 mode.
  The Milestone 1 functional build passed on QIMSI Gold with SMSQ/E.

Diagnostic artifacts:

- `snltcp`: failing 0.1.0 binary; TCP OPEN froze the QL. Retained for diagnosis,
  not a validated release.
- `snltcp011`: 0.1.1 binary; installer lifecycle and guarded TCP OPEN stub
  passed on QIMSI Gold USB / SMSQ/E 3.43. Application I/O is not implemented.
- `snltcp_asm`: supplied 0.1.1 diagnostic source; does not match the older
  `snltcp` 0.1.0 binary.

See `../docs/TCP_OPEN_BINARY_AUDIT.md`. Preserve the failing binary when
assembling a new version; use a different output filename.
