# Import baseline

Verified on November 19, 2026:

- SNL: all 198 inherited tests passed in the local copy.
- TCP: all 5 inherited tests passed in the local copy. The loopback socket
  test required execution outside the sandbox, which denied socket binding.
- All 77 imported files match the manifest SHA-256 hashes.
- The corresponding original source files still match the same hashes.
- SNL guards are unchanged.

No combined transport, assembly build, or QL hardware test has been performed.
