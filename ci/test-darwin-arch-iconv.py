#!/usr/bin/env python3
"""Test actual GNU Make's Darwin ABI and exact iconv provider selection."""
import os
from pathlib import Path
import platform
import shlex
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MAKE = os.environ.get("MAKE", "make")


def run(args, cwd, good=True, expected=None):
    result = subprocess.run(args, cwd=cwd, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=30)
    if (result.returncode == 0) != good or (expected and expected not in result.stdout):
        raise AssertionError(f"{args}: {result.returncode}\n{result.stdout}")
    return result.stdout


with tempfile.TemporaryDirectory(prefix="git-darwin-abi-") as temp:
    work = Path(temp)
    # Include the actual policy after a local config file, as Git does.
    (work / "Makefile").write_text(
        f"include {ROOT}/config.mak.uname\n"
        "-include config.mak\n"
        f"include {ROOT}/config.mak.darwin\n"
        'probe: ; @printf "%s\\n" "arch=$(DARWIN_ARCH)" "host=$(HOST_CPU)" '
        '"brew=$(HOMEBREW_PREFIX)" "rust=$(RUST_TARGETS)" "flags=$(BASIC_CFLAGS)"\n'
    )
    command = [MAKE, "-s", "probe", "uname_S=Darwin", "uname_M=arm64",
               "uname_R=24.0.0"]
    for flags in (
        ["CFLAGS=-arch arm64e"], ["CC=clang --target=arm64e-apple-darwin"],
        ["CFLAGS=--target=arm64e-apple-macos15.0"],
        ["CFLAGS_APPEND=-target arm64e-apple-macosx15.0"],
        ["CPPFLAGS=--target arm64e-apple-darwin24.0.0"],
        ["LDFLAGS=-arch arm64e"], ["DARWIN_ARCH=arm64e"],
    ):
        out = run(command + flags, work)
        for value in ("arch=arm64e", "host=arm64e", "brew=/opt/homebrew",
                      "rust=arm64e-apple-darwin"):
            assert value in out, out
        if flags[0].startswith(("LDFLAGS=", "DARWIN_ARCH=")):
            assert "-arch arm64e" in out, out
    for flags in (
        ["DARWIN_ARCH=arm64", "CFLAGS=-arch arm64e"],
        ["DARWIN_ARCH=arm64e", "CFLAGS=-arch arm64"],
        ["DARWIN_ARCH=arm64e", "CC=clang --target=arm64-apple-darwin"],
        ["DARWIN_ARCH=arm64e", "LDFLAGS_APPEND=-arch x86_64"],
    ):
        run(command + flags, work, False, "conflicts with compiler architecture flags")
    run(command + ["CFLAGS=-arch arm64e -arch arm64"], work, False,
        "cannot share a native Git build")
    run(command + ["DARWIN_ARCH=arm64e", "CC=clang --target=arm64e-apple-ios"],
        work, False, "requires a macOS compiler target")
    run(command + ["DARWIN_ARCH=arm64e", "RUST_TARGETS=aarch64-apple-darwin"],
        work, False, "arm64e requires RUST_TARGETS")
    assert "arch=arm64e" not in run(command + ["CFLAGS=-arch arm64 -arch x86_64"], work)
    assert "host=x86_64" in run(command + ["CC=clang -target x86_64-apple-macosx"], work)
    assert "arch=arm64e" not in run(command + ["CC=clang --target=arm64e-apple-ios"], work)
    assert "arch=ppc" not in run(command + ["CFLAGS=-arch ppc"], work)
    (work / "config.mak").write_text("DARWIN_ARCH=arm64e\n")
    assert "rust=arm64e-apple-darwin" in run(command, work)
    (work / "config.mak").unlink()

    # Compile/link a real provider with a header that maps the public function
    # to a different symbol. A shadowing SDK-style header must not win.
    provider = work / "provider with spaces"
    (provider / "include").mkdir(parents=True)
    (provider / "lib").mkdir()
    wrong = work / "wrong"
    wrong.mkdir()
    (wrong / "iconv.h").write_text("#error wrong iconv header\n")
    (provider / "include/iconv.h").write_text(
        "#define iconv fixture_libiconv\nint fixture_libiconv(void);\n")
    (work / "provider.c").write_text("int fixture_libiconv(void) { return 0; }\n")
    (work / "probe.c").write_text("#include <iconv.h>\nint main(void) { return iconv(); }\n")
    library = provider / "lib/libiconv.dylib"
    native = platform.system() == "Darwin"
    arch = ["-arch", "arm64e"] if native else []
    run(["cc", *arch, "-dynamiclib" if native else "-shared", "-fPIC",
         "provider.c", "-o", str(library)], work)
    makefile = (ROOT / "Makefile").read_text()
    start = makefile.index("ALL_CFLAGS = ")
    flags = makefile[start:makefile.index("\n\nifndef NO_RUST", start)]
    start = makefile.index("ifdef ICONV_LIB\nifdef NO_ICONV")
    selection = makefile[start:makefile.index("ifdef ICONV_OMITS_BOM", start)]
    (work / "Makefile").write_text(
        "lib=lib\n" + flags + "\n" + selection +
        "\nprobe: ; $(CC) $(ALL_CFLAGS) $(BASIC_CFLAGS) probe.c $(EXTLIBS) -o linked\n"
    )
    command = [MAKE, "probe", "CC=cc", f"ICONVDIR={provider}",
               f"ICONV_LIB={library}", f"CPPFLAGS=-I{wrong}",
               f"CFLAGS={shlex.join(arch)}"]
    run(command, work)
    if native:
        magic, cpu, subtype = struct.unpack("<III", (work / "linked").read_bytes()[:12])
        assert (magic, cpu, subtype & 0xffffff) == (0xfeedfacf, 0x0100000c, 2)
        # Linking verifies the ABI and matching symbol; runtime dyld support
        # for third-party arm64e executables is a separate OS policy.
    else:
        run([str(work / "linked")], work)
    run(command + [f"ICONV_LIB={work / 'missing'}"], work, False,
        "does not name a library file")
    run(command + [f"ICONV_INCLUDEDIR={work / 'missing'}"], work, False,
        "does not contain iconv.h")

print("Darwin ABI selection, conflicting options and exact iconv provider: passed")
