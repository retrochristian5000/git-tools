#!/usr/bin/env python3
"""Exercise the real Make/Meson provider-selection blocks with disposable files."""
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def run(argv, cwd, success=True, expected=None):
    result = subprocess.run(argv, cwd=cwd, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    if (result.returncode == 0) != success or (expected and expected not in result.stdout):
        raise RuntimeError(f"{argv}: {result.returncode}\n{result.stdout}")
    return result.stdout


with tempfile.TemporaryDirectory(prefix="git-libintl-") as tmp:
    path = Path(tmp)
    provider = path / "provider with spaces"
    wrong = path / "wrong"
    (provider / "include").mkdir(parents=True)
    (provider / "lib").mkdir()
    wrong.mkdir()
    header = provider / "include/libintl.h"
    header.write_text("#define EXPECTED_INTL 1\n#define dgettext fixture_dgettext\n"
                      "char *fixture_dgettext(const char *, const char *);\n")
    (wrong / "libintl.h").write_text("#error wrong libintl header\n")
    source = path / "lib.c"
    source.write_text("char *fixture_dgettext(const char *d, const char *s)"
                      "{ return (char *)s; }\n")
    library = provider / "lib/libintl.dylib"
    shared = "-dynamiclib" if platform.system() == "Darwin" else "-shared"
    extra = ["-Wl,-install_name," + str(library)] if platform.system() == "Darwin" else []
    run(["cc", shared, "-fPIC", *extra, str(source), "-o", str(library)], path)
    probe = path / "probe.c"
    probe.write_text("#include <libintl.h>\n#ifndef EXPECTED_INTL\n#error wrong provider\n"
                     "#endif\nint main(void) { return dgettext(\"git\",\"probe\") == 0; }\n")
    make = (ROOT / "Makefile").read_text()
    flags = make[make.index("ALL_CFLAGS = "):make.index("\n\nifndef NO_RUST",
                                                        make.index("ALL_CFLAGS = "))]
    selection = make[make.index("# A custom Darwin prefix"):make.index("ifdef NEEDS_SOCKET",
                                    make.index("# A custom Darwin prefix"))]
    track = make[make.index("TRACK_LDFLAGS = "):make.index("\nifdef RUNTIME_PREFIX",
                                                          make.index("TRACK_LDFLAGS = "))]
    (path / "Makefile").write_text("uname_S=Darwin\nlib=lib\nlibpath_template=-L$(1)\n"
        + flags + "\n" + selection + "\n" + track + "\n.PHONY: FORCE\n"
        + "all: GIT-LDFLAGS\n\t$(CC) $(ALL_CFLAGS) probe.c $(ALL_LDFLAGS) $(EXTLIBS) -o probe\n")
    command = ["make", "all", f"LIBINTL_PATH={provider}", f"CPPFLAGS=-I{wrong}"]
    run(command, path)
    run([str(path / "probe")], path)
    assert str(library) in (path / "GIT-LDFLAGS").read_text()
    alternate = provider / "lib/other-intl.dylib"
    shutil.copyfile(library, alternate)
    run([*command, f"LIBINTL_LIB={alternate}"], path)
    assert str(alternate) in (path / "GIT-LDFLAGS").read_text()
    run([*command, f"LIBINTL_LIB={path / 'missing.dylib'}"], path, False,
        "does not name a library file")
    run([*command, f"LIBINTL_PATH={wrong}"], path, False,
        "does not contain a Darwin libintl library")
    run([*command, f"LIBINTL_LIB={library}", "NO_GETTEXT=1"], path, False,
        "conflicts with NO_GETTEXT")

    # Use the actual Meson selection code without building the rest of Git.
    meson = (ROOT / "meson.build").read_text()
    start = meson.index("msgfmt = find_program('msgfmt'")
    end = meson.index("if intl.found()\n  libgit_dependencies", start)
    (path / "meson.build").write_text(
        "project('intl-fixture', 'c')\nfs = import('fs')\n"
        "compiler = meson.get_compiler('c')\nprogram_path = []\n"
        + meson[start:end] + "\nif intl.found()\n"
        " executable('fixture', 'probe.c', dependencies: intl)\nendif\n")
    shutil.copyfile(ROOT / "meson_options.txt", path / "meson_options.txt")
    cross = []
    if platform.system() != "Darwin":
        # Linux tests path selection using native code with a simulated Darwin
        # target identity. The macOS CI independently tests actual dylibs.
        (path / "cross.ini").write_text("[binaries]\nc = 'cc'\nar = 'ar'\n"
            "[host_machine]\nsystem = 'darwin'\ncpu_family = 'aarch64'\n"
            "cpu = 'aarch64'\nendian = 'little'\n")
        cross = ["--cross-file", "cross.ini"]
    setup = ["meson", "setup"]
    options = [*cross, "-Dgettext=enabled", "-Dgettext_catalogs=false",
               f"-Dmacos_gettext_prefix={provider}"]
    run([*setup, "valid", *options], path)
    run(["meson", "compile", "-C", "valid"], path)
    run([str(path / "valid/fixture")], path)
    run([*setup, "bad-header", *options, f"-Dc_args=-I{wrong}"], path, False,
        "Missing or unusable libintl provider")
    run([*setup, "bad-prefix", *options,
         f"-Dmacos_gettext_prefix={path / 'missing'}"], path, False,
        "Missing or unusable libintl provider")
    run([*setup, "relative-prefix", *options, "-Dmacos_gettext_prefix=relative"], path, False,
        "absolute provider path")
    run([*setup, "disabled", *options, "-Dgettext=disabled"], path, False,
        "requires gettext")
    print("Make and Meson exact libintl provider, header precedence and failure checks passed")
