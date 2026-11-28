# Third-party components

| Component | Version / revision | Use | License |
|---|---|---|---|
| nlohmann/json | 3.11.3 (`9cca280a4d0ccf0c08f47a99aa71d1b0e52f8d03`) | JSON parsing (UI composition, configuration); compiled into the library | MIT, `third_party/nlohmann/LICENSE.MIT` |
| {fmt} | 11.2.0 (`40626af88bd7df9a5fb80be7b25ac85b122d6c21`) | header-only formatting required by the Preloader logger | MIT-style {fmt} license, `third_party/fmt/LICENSE` |
| LiteLDev/preloader-android | `cc08b40a31471d3e2dedb267f5f17b28da2b0604` | public SDK headers (`pl/*.hpp`) for compilation; `libpreloader.so` is supplied at runtime by LeviLaunchroid and is not shipped | upstream repository carries no license file at this revision; only its public interface headers are vendored for building |
| Android NDK r28c libc++ | runtime `libc++_shared.so` provided by the game | C++ standard library (shared with the game) | Apache-2.0 WITH LLVM-exception |

Test-only input (fetched at build time, never redistributed): Mojang/bedrock-samples tag
`v1.26.60.5`, files `resource_pack/ui/inventory_screen.json` and
`resource_pack/ui/inventory_screen_pocket.json`.

Minecraft is a trademark of Mojang Synergies AB. No Minecraft binaries or assets are included
in the package or the source archive.
