# SNLTCP 1.1.3 resident installer

Follow the [installation instructions](../README.md#install-the-ql-driver)
for the release binary and loader. Disable earlier SNL and TCP drivers before
loading SNLTCP.

On SMSQ/E, the loader reserves memory with RESPR, loads the binary, and calls
its entry point. The driver opens the job-zero serial channel and registers
`SNL1_` through `SNL8_` and `TCP_`. The daemon can start after installation.
The first device operation establishes the session once the daemon is running.

## Verify installation

1. Check for the `SNLTCP Driver 1.1.3` banner and `Install result: 0`.
   The loader reports flags 15 and stage 8 for a completed installation.
2. Start the configured daemon and run `DIR SNL1_` to verify the first mapping.
3. Connect to a known listening TCP service with QLTerm to verify TCP access.

If CALL reports an error in the loader, enter `GO TO 100` to display the
diagnostics. A zero daemon session flag is expected before the first
successful handshake.
