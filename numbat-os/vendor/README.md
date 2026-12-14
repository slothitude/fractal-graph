# vendor/ — staged binaries and the pinned sources that build them

Binary blobs never enter the git tree (TELEGRAM.md §4, the .gitignore law).
What lives here is documented; what is committed is only this README and the
pinned build script.

## vendor/tdjson/ — the REAL TDLib JSON library (gitignored)

- `tdjson.dll` + `libssl-3-x64.dll` + `libcrypto-3-x64.dll` + `libz.dll`
- the ForNeVeR/tdlib.native **1.8.71** prebuilt, digest-verified at stage
  time (2026-12-15); see README.md "Live-fire status"
- used by `tdjson_smoke` (credential-free load smoke, SPEC-37 owner gate 1)
  and — at M7, owner-gated — by the live daemon. Never committed.

## vendor/jsonc/ — pinned json-c for the Windows/MinGW leg (binaries gitignored)

The MinGW-Builds gcc 15.2.0 toolchain on Rog ships no json-c and no package
manager, so the daemon's json-c legs could not compile there. This is the
pinned, reproducible fix:

| what | value |
|---|---|
| release | json-c **0.19** |
| tag | `json-c-0.19-20260627` |
| tarball | `https://github.com/json-c/json-c/releases/download/json-c-0.19-20260627/json-c-0.19.tar.gz` |
| sha256 | `37ad0249902e301bd9052bf712e511fcc6acff4ecaad4b5900aad9ce564e26de` |
| build | `bash vendor/build_jsonc.sh` (CMake + Ninja, static `libjson-c.a`) |

Layout after a build (all of it gitignored except nothing — every artifact
here is reproducible from the script):

- `src/` — the fetched tarball (sha256-checked) and the extracted tree
- `build/` — the CMake build tree
- `include/json-c/*.h` — the pinned headers
- `lib/libjson-c.a` — the static library the Windows build links

Laws:

- **Linux never links this.** Lappy keeps the distro `libjson-c-dev`; the
  vendored copy exists for the Windows build matrix only.
- **Rebuild, never commit.** `vendor/jsonc/lib`, `vendor/jsonc/include`,
  `vendor/jsonc/src`, `vendor/jsonc/build` and the tarball are gitignored;
  if they are lost, `bash vendor/build_jsonc.sh` regenerates them byte-pinned.
- The sha256 is checked on every fetch; a mismatch aborts the build.
