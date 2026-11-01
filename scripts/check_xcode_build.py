# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Build a package that depends on SpirvTools with Xcode for macOS, next to
another library xcframework, and run it.

    uv run scripts/build_spirv_tools.py
    uv run scripts/check_xcode_build.py     # against Artifacts/, as SPIRV_TOOLS_ARTIFACTS=1

Xcode copies every library xcframework's Headers/ into the one
$(BUILT_PRODUCTS_DIR)/include/, so two that both have a module.modulemap at
the root of Headers/ fail the build before anything compiles ("Multiple
commands produce '…/include/module.modulemap'"). NucleantVulkan's
wgpu_native.xcframework has one there, and an app that draws with
NucleantUI and compiles its shaders with PyShader links both. The other
xcframework here, COther, is shaped like wgpu_native's; `swift build` copies
no headers, so only an Xcode build shows the collision.

The consumer is made in scripts/.work/xcode-check, with its own derived
data.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

# --- Paths -----------------------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent
PACKAGE_ROOT = SCRIPT_DIR.parent
ARCHIVE = PACKAGE_ROOT / "Artifacts" / "CSpirvTools.xcframework.zip"
DEFAULT_WORK_DIR = SCRIPT_DIR / ".work" / "xcode-check"

ARCHITECTURES = ("arm64", "x86_64")
DEPLOYMENT_TARGET = "14.0"

# --- The consumer ----------------------------------------------------------

OTHER_HEADER = "int other_answer(void);\n"
OTHER_SOURCE = "int other_answer(void) { return 42; }\n"
# At the root of Headers/, as in wgpu_native.xcframework.
OTHER_MODULEMAP = """module COther {
    header "other.h"
    export *
}
"""

CONSUMER_MANIFEST = """// swift-tools-version: 6.1
import PackageDescription

let package = Package(
    name: "Consumer",
    platforms: [.macOS(.v14)],
    dependencies: [
        .package(path: "{package_root}"),
    ],
    targets: [
        .binaryTarget(name: "COther", path: "COther.xcframework"),
        .executableTarget(name: "Consumer", dependencies: [
            "COther",
            .product(name: "SpirvTools", package: "SpirvTools"),
        ]),
    ]
)
"""

CONSUMER_MAIN = """import COther
import SpirvTools

let tools = SpirvContext()
let words = try tools.assemble(\"\"\"
    OpCapability Shader
    OpMemoryModel Logical GLSL450
    OpEntryPoint GLCompute %main "main"
    OpExecutionMode %main LocalSize 1 1 1
    %void = OpTypeVoid
    %fn = OpTypeFunction %void
    %main = OpFunction %void None %fn
    %entry = OpLabel
    OpReturn
    OpFunctionEnd
    \"\"\")
if let error = tools.validate(words) { fatalError("\\(error)") }
precondition(other_answer() == 42)
print("SPIRV-Tools \\(SpirvContext.version): assembled and validated \\(words.count) words, next to COther")
"""


def log(message: str) -> None:
    print(f"[check_xcode_build] {message}", flush=True)


def run(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    log("$ " + " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def require(tool: str) -> str:
    path = shutil.which(tool)
    if path is None:
        sys.exit(f"error: {tool} not found on PATH")
    return path


def make_other(work_dir: Path, consumer: Path) -> None:
    """COther.xcframework: a static library, its module map at the root of Headers/."""
    src = work_dir / "other"
    include = src / "include"
    include.mkdir(parents=True)
    (include / "other.h").write_text(OTHER_HEADER)
    (include / "module.modulemap").write_text(OTHER_MODULEMAP)
    (src / "other.c").write_text(OTHER_SOURCE)
    arch_flags = [flag for arch in ARCHITECTURES for flag in ("-arch", arch)]
    run(["xcrun", "clang", "-c", *arch_flags, f"-mmacosx-version-min={DEPLOYMENT_TARGET}",
         str(src / "other.c"), "-o", str(src / "other.o")])
    run(["libtool", "-static", "-o", str(src / "libCOther.a"), str(src / "other.o")])
    run(["xcodebuild", "-create-xcframework", "-library", str(src / "libCOther.a"), "-headers", str(include),
         "-output", str(consumer / "COther.xcframework")])


def make_consumer(work_dir: Path) -> Path:
    consumer = work_dir / "Consumer"
    (consumer / "Sources" / "Consumer").mkdir(parents=True)
    (consumer / "Package.swift").write_text(CONSUMER_MANIFEST.format(package_root=PACKAGE_ROOT))
    (consumer / "Sources" / "Consumer" / "main.swift").write_text(CONSUMER_MAIN)
    make_other(work_dir, consumer)
    return consumer


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    args = parser.parse_args()

    if sys.platform != "darwin":
        sys.exit("error: an Xcode build needs macOS")
    for tool in ("xcrun", "libtool", "xcodebuild"):
        require(tool)
    if not ARCHIVE.is_file():
        sys.exit(f"error: no {ARCHIVE.relative_to(PACKAGE_ROOT)}: run scripts/build_spirv_tools.py first")

    work_dir: Path = args.work_dir.resolve()
    if work_dir.exists():
        shutil.rmtree(work_dir)
    consumer = make_consumer(work_dir)

    derived_data = work_dir / "DerivedData"
    env = os.environ | {"SPIRV_TOOLS_ARTIFACTS": "1"}
    run(["xcodebuild", "build", "-scheme", "Consumer", "-destination", "platform=macOS",
         "-derivedDataPath", str(derived_data)], cwd=consumer, env=env)
    run([str(derived_data / "Build" / "Products" / "Debug" / "Consumer")])
    log("the Xcode build links CSpirvTools next to COther")
    return 0


if __name__ == "__main__":
    sys.exit(main())
