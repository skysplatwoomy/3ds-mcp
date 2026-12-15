# Sources and notices

The project is distributed under [GNU GPL version 3 or later](LICENSE) except for the separately licensed components below. The optional [telemetry SDK](console/sdk/LICENSE) and [sample](examples/telemetry/main.c) are MIT licensed. Preserve notices when using these materials. This is an independent, modified build. It is not a release or endorsement by LumaTeam, devkitPro, Nintendo or any example project.

## Handheld and simulator

- [Luma3DS](https://github.com/LumaTeam/Luma3DS) by Aurora Wright, TuxSH and contributors. The service modifies Rosalina for this project. The source and integration anchors include material copyright 2016–2020 Aurora Wright and TuxSH, licensed under GPL-3.0-or-later, with [additional terms under sections 7.b and 7.c](https://github.com/LumaTeam/Luma3DS/blob/v13.5/sysmodules/rosalina/source/input_redirection.c#L1-L25) concerning preservation of notices, attribution and identification of modifications. Individual upstream notices remain in place. [Profiles](src/three_ds_mcp/releases.json) pin the inputs, [integration](scripts/rosalina.py) applies the changes, and [the build](scripts/build_console.py) links the custom code in `console/common` and `console/resident` into each release. The local kit includes each original pinned source tarball and the complete modifications and build scripts. Consult [compatibility](docs/COMPATIBILITY.md) for the effects on stock features.
- [Monocypher 4.0.3](https://github.com/LoupVaillant/Monocypher/tree/ab2b16dd619ad5f6979a4fbe69cfa324a6fcc35f), copyright 2017–2020 Loup Vaillant, BSD-2-Clause OR CC0-1.0. The unmodified [source](console/vendor/monocypher/monocypher.c) and [header](console/vendor/monocypher/monocypher.h) contain the full notices and disclaimers.
- [libctru](https://github.com/devkitPro/libctru) from devkitPro and contributors is linked by the ARM builds. Its license notice follows.

  This software is provided 'as-is', without any express or implied
  warranty.  In no event will the authors be held liable for any
  damages arising from the use of this software.

  Permission is granted to anyone to use this software for any
  purpose, including commercial applications, and to alter it and
  redistribute it freely, subject to the following restrictions:

  1. The origin of this software must not be misrepresented; you
     must not claim that you wrote the original software. If you use
     this software in a product, an acknowledgment in the product
     documentation would be appreciated but is not required.
  2. Altered source versions must be plainly marked as such, and
     must not be misrepresented as being the original software.
  3. This notice may not be removed or altered from any source
     distribution.

## Source of the modifications

The public repository supplies the code and build instructions for the 3ds-mcp changes. The build downloads the exact official Luma sources by commit and checks their SHA-256 digests before applying the integration script. [The release matrix](docs/COMPATIBILITY.md#release-matrix) links each corresponding upstream source tree. No Nintendo firmware, commercial content, signing keys, stock Luma binary or compiled module is checked in.

Changes by the 3ds-mcp contributors in December 2026 add an authenticated service, replace the stock network control and debugger listeners, adapt the menu and integrate the worker with suspend, restart and shutdown. The system module is a modified Rosalina. The PC client and manager are independent applications. Preserve all notices and provide corresponding source and build instructions if redistributing compiled GPL components.

## Tooling and references

[devkitARM](https://devkitpro.org/), [makerom](https://github.com/3DSGuy/Project_CTR), [bannertool](https://github.com/diasurgical/bannertool) and [buildtools](https://github.com/Steveice10/buildtools) are separate build tools. Their downloads are excluded from the kit. See [the tool pins](scripts/toolchain.py). Python packages and optional test dependencies are declared in [pyproject.toml](pyproject.toml) and installed separately with their own licenses.

The [application manifest](tests/homebrew.json) identifies optional test input downloads from their authors. They are neither bundled nor executed. The independent [source review](docs/COMPATIBILITY.md) also references Checkpoint, FBI, InputRedirectionClient-Qt and NTR-HR. The project does not require their binaries. Nothing here distributes user games, saves or Nintendo system software.
