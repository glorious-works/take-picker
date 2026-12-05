"""Collect the licence notices for everything else PyInstaller puts in Take Picker.app.
take-picker.spec calls collect() after its Analysis, in the app venv's Python, and ships what it
writes to build/bundle-licences as Contents/Resources/licences/<name>.

Each file the Analysis bundles is traced to where it came from:
- a distribution installed in build/app-venv, by its RECORD. That distribution's licence files
  ship: everything in its .dist-info/licenses, and any LICENSE, COPYING, NOTICE or similar file it
  installed, which covers what most wheels vendor (scikit-learn's libomp, scipy's and numba's
  third-party code, llvmlite's LLVM, soundfile's libsndfile, soxr's libsoxr). UPSTREAM adds what a
  wheel leaves out: code compiled into it without a notice, or a wheel with no licence file at all.
- the python.org Python the venv was made from: its LICENSE.txt, plus UPSTREAM["Python"] for the
  libraries python.org builds into it (OpenSSL, ncurses, mpdecimal, xz, SQLite).
- this repository, including build/ffmpeg: covered by licences/Take Picker and licences/ffmpeg.
PyAV (av) is covered separately, in licences/PyAV, by pyav_sources.py.

A wheel with a Rust extension (tokenizers, hf-xet) also ships the notices of the crates compiled
into it, in licences/<name>/crates, listed in licences/<name>/crates.txt: see crates().

Anything else fails the build: a file from nowhere known, a bundled distribution with no licence
text, a version that differs from its UPSTREAM pin, or a pin for something no longer bundled. The
texts are never written by hand, and are not committed (they name their authors).
"""
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / "build" / "app-venv"
OUT = ROOT / "build" / "bundle-licences"       # ships as Contents/Resources/licences/<name>
CACHE = ROOT / "build" / "licence-sources"     # upstream files, read only for their notices

# Covered elsewhere in Contents/Resources/licences: distribution name -> its folder there
COVERED = {"take-picker": "Take Picker", "av": "PyAV"}

# File names that hold a licence or notice, wherever a distribution installed them
LICENCE_NAME = re.compile(r"(?i)licen[cs]e|copying|copyright|notice|patents|third.?party")

CPYTHON = "6280bb547840b609feedb78887c6491af75548e8"   # v3.13.3, as python.org built it
TOKENIZERS = "301277072263fb3830eb66eec7e47adadf76f1dc"   # v0.23.3
XET_CORE = "e551f0a75f989b8ee1a474c5f83c80ad4903f84d"     # v1.8.0, hf_xet's tag
SPDX = "31ba1a50e5397e00a304dbadc76531740e89ee48"         # spdx/license-list-data v3.29.0
OBJC2 = 401079899                                         # the objc2 crates' repository


def raw(repo, commit, path):
    return f"https://raw.githubusercontent.com/{repo}/{commit}/{path}"


def by_id(repo_id, commit, path):
    """A file from a GitHub repository under a person's account, by the repository's id, so that
    this public repository names no one."""
    return f"https://api.github.com/repositories/{repo_id}/contents/{path}?ref={commit}"


def crate(name, version):
    return f"https://static.crates.io/crates/{name}/{name}-{version}.crate"


def pypi(path):
    return f"https://files.pythonhosted.org/packages/{path}"


# name: (pinned version, [(url, sha256, what to ship)]). What to ship is the file name to give a
# single file, {path in the archive: file name} for an archive, or None for an upstream build
# recipe that every archive after it must be pinned in (by sha256, or md5 where it has only that).
# A file name ending in -notice takes only the opening comments of a C or C++ source file.
UPSTREAM = {
    # python.org's macOS installer builds these libraries into the framework (Mac/BuildScript/
    # build-installer.py): OpenSSL and ncurses as dylibs, the rest inside _decimal, _lzma and
    # _sqlite3. Doc/license.rst covers the code inside CPython itself (expat, HACL*, and so on).
    "Python": ("3.13.3", [
        (raw("python/cpython", CPYTHON, "Mac/BuildScript/build-installer.py"),
         "1fc0b6f9d8a194c168510d6e5f1dfe4156d150f4607262bdc3d047dd2f4b5bb7", None),
        (raw("python/cpython", CPYTHON, "Doc/license.rst"),
         "62f2c9c2c75d511170eb464ad5f83b78cc1f37eb2eb49c2846c9aa6c4557ee99", "license.rst"),
        ("https://github.com/openssl/openssl/releases/download/openssl-3.0.16/openssl-3.0.16.tar.gz",
         "57e03c50feab5d31b152af2b764f10379aecd8ee92f16c985983ce4a99f7ef86",
         {"openssl-3.0.16/LICENSE.txt": "OpenSSL-LICENSE.txt"}),
        ("https://ftp.gnu.org/gnu/ncurses/ncurses-6.5.tar.gz",
         "136d91bc269a9a5785e5f9e980bc76ab57428f604ce3e5a5a90cebc767971cc6",
         {"ncurses-6.5/COPYING": "ncurses-COPYING"}),
        ("https://www.bytereef.org/software/mpdecimal/releases/mpdecimal-4.0.0.tar.gz",
         "942445c3245b22730fd41a67a7c5c231d11cb1b9936b9c0f76334fb7d0b4468c",
         {"mpdecimal-4.0.0/COPYRIGHT.txt": "mpdecimal-COPYRIGHT.txt"}),
        ("https://tukaani.org/xz/xz-5.2.3.tar.gz",   # the recipe pins its md5
         "71928b357d0a09a12a4b4c5fafca8c31c19b0e7d3b8ebb19622e96f26dbf28cb",
         {"xz-5.2.3/COPYING": "xz-COPYING"}),
        ("https://sqlite.org/2025/sqlite-autoconf-3490100.tar.gz",
         "106642d8ccb36c5f7323b64e4152e9b719f7c0215acf5bfeac3d5e7f97b59254",
         {"sqlite-autoconf-3490100/sqlite3.h": "SQLite-sqlite3.h-notice"}),
    ]),
    # The wheel has no licence file. libctranslate2 also has third_party code compiled in (on
    # arm64 macOS, python/tools/prepare_build_environment_macos.sh builds with Ruy, and ruy brings
    # cpuinfo): the submodule commits are CTranslate2's own at its tag.
    "ctranslate2": ("4.9.2", [
        (raw("OpenNMT/CTranslate2", "270f605ba80d3c4dc5a73e6a40351420b3deab25", "LICENSE"),
         "54aa79d9fe3c09e67a16dcd95b9e88676405a6ec174efda31036983cf7672ecb", "LICENSE"),
        (raw("OpenNMT/CTranslate2", "270f605ba80d3c4dc5a73e6a40351420b3deab25",
             "third_party/neon_mathfun.h"),
         "e53d5908ec0fd95d39c38465ab45e3dc1096b4a575cefe8606d84c9834df1932",
         "neon_mathfun.h-notice"),
        (by_id(329944943, "bd4533f1f70c2b975cbd5769a60d8eaaea1d2233", "LICENSE.txt"),
         "712a867cc12ebfcdecf6cea097f5aa7ec5acaa435a8f818c9f370960df35acbf",
         "BS_thread_pool-LICENSE.txt"),   # thread-pool v5.1.0, the version of its BS_thread_pool.hpp
        (raw("google/ruy", "363f252289fb7a1fba1703d99196524698cb884d", "LICENSE"),
         "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30", "ruy-LICENSE"),
        (raw("pytorch/cpuinfo", "082deffc80ce517f81dc2f3aebe6ba671fcd09c9", "LICENSE"),
         "8e7e60636c3aa0cb03571a1a841ce5697f9551ff92b3c426c2561613d15ade70", "cpuinfo-LICENSE"),
        (by_id(26038648, "76fb40d95455f249bd70824ecfcae7a8f0930fa3", "LICENSE"),   # spdlog
         "a7241a379cb98d37788f82c2fc2e484c3ae85dae881fd3406f0637644850926f", "spdlog-LICENSE"),
        (by_id(26038648, "76fb40d95455f249bd70824ecfcae7a8f0930fa3",
               "include/spdlog/fmt/bundled/fmt.license.rst"),
         "825c9324e70f8c839c8ba910543dd4a7daee243b86ef960594c11381a19980b8", "fmt-LICENSE.rst"),
    ]),
    # The wheel has no licence file. The crates it compiles in are covered by CARGO_LOCKS.
    "tokenizers": ("0.23.3", [
        (raw("huggingface/tokenizers", TOKENIZERS, "LICENSE"),
         "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4", "LICENSE"),
    ]),
    # PyYAML's wheels compile in libyaml (LIBYAML_REF in .github/workflows/ci.yaml at 6.0.4)
    "PyYAML": ("6.0.4", [
        (raw("yaml/libyaml", "fc96aa689026e314f2177e69a2903ef045aec571", "License"),   # tag 0.2.6
         "c40112449f254b9753045925248313e9270efa36d226b22d82d4cc6c43c57f29", "libyaml-License"),
    ]),
    # No licence file in these wheels: from their sdists on PyPI, or for proxy_tools, whose sdist
    # has none either, its repository's latest commit (LICENSE.txt has not changed since before
    # 0.1.0, its only release, was uploaded)
    "pyobjc-core": ("13.1", [
        (pypi("36/5f/b14b6b66a38f628af7a0983728f8d7360f17b68075bcd86631872aa7bb71/pyobjc_core-13.1.tar.gz"),
         "fd73c9020389c325d2045992134a8d89f8f554b46084c8ff36fe05a54bc9996e",
         {"pyobjc_core-13.1/License.txt": "License.txt"}),
    ]),
    "pyobjc-framework-UniformTypeIdentifiers": ("13.1", [
        (pypi("c0/e7/bec848be91687c4beb3512b3b334448a164948db28b237719927ee63de1e/"
              "pyobjc_framework_uniformtypeidentifiers-13.1.tar.gz"),
         "a2d8c9e94528dda9e6b95b1a1fd407c8ce33092b5ed7df869a634cdb82889d1a",
         {"pyobjc_framework_uniformtypeidentifiers-13.1/License.txt": "License.txt"}),
    ]),
    "proxy_tools": ("0.1.0", [
        (by_id(19470769, "db43f1e35d4f90a65c5a4d56d9e9af88212ec6e6", "LICENSE.txt"),
         "a428fb8a2e762af3eb0a6edbbb88e9b42ccfee80fd9b423958bcacf9b9abbfe4", "LICENSE.txt"),
    ]),
}

# Wheels with a Rust extension: name: (pinned version, its Cargo.lock at that tag, sha256). Every
# crate in the wheel's own SBOM must be one this lock pins, with the same checksum. See crates().
CARGO_LOCKS = {
    "tokenizers": ("0.23.3", raw("huggingface/tokenizers", TOKENIZERS, "bindings/python/Cargo.lock"),
                   "afcedf7f2ebe008b068d7afd25e77f7d9d8e433c24153bc35a1eb5611083ee5b"),
    "hf-xet": ("1.8.0", raw("huggingface/xet-core", XET_CORE, "hf_xet/Cargo.lock"),
               "9f185fbac4a0d16444956b8fde15eb99470a8c3716ec58b38a7c1da1171ea3ad"),
}

# A crate that compiles in C or C++ whose notice is in its source, not in a licence file:
# "name version": {path in the crate: file name}, each file name ending in -notice
CRATE_SOURCE_NOTICES = {
    "esaxx-rs 0.1.10": {"src/esa.hxx": "esa.hxx-notice", "src/sais.hxx": "sais.hxx-notice"},
}


def spdx(licence, sha256):
    """A licence's standard text from SPDX's licence list, for a crate whose source has none."""
    return raw("spdx/license-list-data", SPDX, f"text/{licence}.txt"), sha256, f"{licence}.txt"


MIT = spdx("MIT", "b05785f9f18e6716bab63424b11454513b9943a222595b70411009202fc592b5")
ZLIB = spdx("Zlib", "bfb1112d49db5b1daecdfef24bd7e2f3ea0bafb33aa67aa0ab51e2bf8407c03d")
APACHE = spdx("Apache-2.0", "074e6e32c86a4c0ef8b3ed25b721ca23aca83df277cd88106ef7177c354615ff")


def objc2(commit, *texts):
    """The objc2 crates' repository has a LICENSE.md that names each crate's licence, and no
    licence text: those come from SPDX."""
    return commit, [(by_id(OBJC2, commit, "LICENSE.md"),
                     "7f976f7e9cb2d87df7230606feb932c3f21ac0e664045a775b600046ff850c54",
                     "LICENSE.md"), *texts]


# Crates that package no licence file: "name version": (the commit its .cargo_vcs_info.json names,
# [(url, sha256, file name)]): the licence files in its repository at that commit, and the SPDX
# text of each licence it declares where the repository has none.
CRATE_REPO_LICENCES = {
    "defmt-parser 1.0.0": ("4a8cdb44891ed57b8ff5a023b6bec7137c48708f", [
        (raw("knurling-rs/defmt", "4a8cdb44891ed57b8ff5a023b6bec7137c48708f", "LICENSE-APACHE"),
         "8173d5c29b4f956d532781d2b86e4e30f83e6b7878dce18c919451d6ba707c90", "LICENSE-APACHE"),
        (raw("knurling-rs/defmt", "4a8cdb44891ed57b8ff5a023b6bec7137c48708f", "LICENSE-MIT"),
         "2710a622a896bba67356913d4d0492cab5465f61b2ecce6d880aeb483834fb50", "LICENSE-MIT"),
    ]),
    "dispatch2 0.3.1": objc2("8852b424193ca41602281b3d7540d7c8ed51e49a", ZLIB, APACHE, MIT),
    "objc2 0.6.4": objc2("8852b424193ca41602281b3d7540d7c8ed51e49a", MIT),
    "objc2-core-foundation 0.3.2": objc2("7b1abfd750a2cacaea71d6a56ecfb83cb7de560b", ZLIB, APACHE, MIT),
    "objc2-encode 4.1.0": objc2("8d214f5477365ffcbcbb7de058c86ed9a518efb7", MIT),
    "objc2-foundation 0.3.2": objc2("7b1abfd750a2cacaea71d6a56ecfb83cb7de560b", MIT),
    "objc2-io-kit 0.3.2": objc2("7b1abfd750a2cacaea71d6a56ecfb83cb7de560b", ZLIB, APACHE, MIT),
    "objc2-open-directory 0.3.2": objc2("7b1abfd750a2cacaea71d6a56ecfb83cb7de560b", ZLIB, APACHE, MIT),
    "objc2-system-configuration 0.3.2": objc2("7b1abfd750a2cacaea71d6a56ecfb83cb7de560b",
                                              ZLIB, APACHE, MIT),
}
CRATES_IO = "registry+https://github.com/rust-lang/crates.io-index"


def fail(message):
    sys.exit(f"bundle_licences: {message}")


def fetch(url, sha256):
    path = CACHE / f"{sha256[:16]}-{url.split('?')[0].rsplit('/', 1)[1]}"   # many are LICENSE
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        raw_file = ["-H", "Accept: application/vnd.github.raw"] if "api.github.com" in url else []
        subprocess.run(["curl", "-sSfL", *raw_file, "-o", str(part), url], check=True)
        part.rename(path)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        fail(f"{url} has sha256 {hashlib.sha256(data).hexdigest()}, expected {sha256}")
    return path, data


def opening_comments(data):
    """The comment blocks a C or C++ source file opens with, where its notice is."""
    rest, blocks = data.decode().lstrip(), []
    while rest.startswith("/*"):
        end = rest.index("*/") + 2
        blocks.append(rest[:end])
        rest = rest[end:].lstrip()
    if not blocks:
        fail("expected a source file that opens with its notice in a comment")
    return ("\n\n".join(blocks) + "\n").encode()


def notice(name, data):
    """A source file's notice is its opening comments; any other file ships whole."""
    return opening_comments(data) if name.endswith("-notice") else data


def upstream(name, installed, folder):
    """Write a component's pinned upstream notices into folder."""
    version, sources = UPSTREAM[name]
    if installed != version or (name == "Python" and not CPYTHON.startswith(sys._git[2])):
        fail(f"the app bundles {name} {installed}, but its notices in packaging/bundle_licences.py "
             f"are pinned to {version}. Update UPSTREAM there (see AGENTS.md).")
    recipe = None
    for url, sha256, ship in sources:
        path, data = fetch(url, sha256)
        if ship is None:
            recipe = data.decode()
        elif isinstance(ship, str):
            (folder / ship).write_bytes(notice(ship, data))
        else:
            if recipe is not None and sha256 not in recipe and hashlib.md5(data).hexdigest() not in recipe:
                fail(f"{url} is not the archive {name}'s build recipe pins")
            with tarfile.open(path) as tar:
                for member, out in ship.items():
                    (folder / out).write_bytes(notice(out, tar.extractfile(member).read()))


def dist_licences(dist, folder):
    """Copy a distribution's own licence files into folder. Returns how many it has."""
    count = 0
    for f in dist.files or []:
        top = f.parts[0]
        if top.endswith(".dist-info") and len(f.parts) > 2 and f.parts[1] == "licenses":
            relative = Path(*f.parts[2:])
        elif top.endswith(".dist-info"):
            relative = Path(*f.parts[1:])
            if not LICENCE_NAME.search(f.name):
                continue
        elif LICENCE_NAME.search(f.name):
            relative = Path(*f.parts)
        else:
            continue
        if f.suffix in (".py", ".pyc"):
            continue
        data = Path(dist.locate_file(f)).read_bytes()
        target = folder / relative
        if target.exists():
            if target.read_bytes() != data:
                fail(f"{dist.metadata['Name']} has two different licence files at {relative}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        count += 1
    return count


def licence_of(dist):
    meta = dist.metadata
    if meta.get("License-Expression"):
        return meta["License-Expression"]
    classifiers = [c.rsplit(" :: ", 1)[1] for c in meta.get_all("Classifier") or []
                   if c.startswith("License ::")]
    licence = (meta.get("License") or "").strip()
    return "; ".join(classifiers) or (licence if "\n" not in licence and len(licence) < 60 else "")


def cargo_sboms(dist):
    """The SBOMs cargo-cyclonedx wrote into a wheel (maturin puts them in .dist-info/sboms)."""
    boms = []
    for f in dist.files or []:
        if f.parts[0].endswith(".dist-info") and f.parts[1:2] == ("sboms",):
            bom = json.loads(Path(dist.locate_file(f)).read_text())
            tools = bom.get("metadata", {}).get("tools", [])
            tools = tools.get("components", []) if isinstance(tools, dict) else tools
            if any(tool.get("name") == "cargo-cyclonedx" for tool in tools):
                boms.append(bom)
    return boms


def crate_notices(key, path, out, used):
    """Write a downloaded crate's licence files, and the notices in CRATE_SOURCE_NOTICES, into
    out. Returns its .cargo_vcs_info.json, or None."""
    top = key.replace(" ", "-") + "/"
    wanted = dict(CRATE_SOURCE_NOTICES.get(key, {}))
    if wanted:
        used.add(key)
    vcs = None
    with tarfile.open(path) as tar:
        for member in tar.getmembers():
            relative = member.name.removeprefix(top)
            if not member.isfile():
                continue
            if relative == member.name or {"", ".", ".."} & set(relative.split("/")):
                fail(f"{path.name} holds {member.name}, outside {top}")
            if relative == ".cargo_vcs_info.json":
                vcs = json.loads(tar.extractfile(member).read())
            if relative in wanted:
                target = out / wanted.pop(relative)
            elif LICENCE_NAME.search(relative.rsplit("/", 1)[-1]) and not relative.endswith(".rs"):
                target = out / relative
            else:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(notice(target.name, tar.extractfile(member).read()))
    if wanted:
        fail(f"{key} has no {', '.join(wanted)}, which CRATE_SOURCE_NOTICES names")
    return vcs


def crates(dist, folder, used):
    """Ship the notices of the Rust crates compiled into a wheel's extension module, in
    folder/crates/<crate>-<version>, and list them in folder/crates.txt with each one's declared
    licence and source. Returns how many it lists.

    The crates are those in the wheel's own SBOM, which cargo-cyclonedx writes from the build. It
    covers every target and marks build-time crates "excluded", which are left out; so it still
    names some crates the macOS binary does not link (Windows APIs, procedural macros), whose
    notices ship too. Every crate whose source path the binary names has to be in it. A crate
    with no licence file of its own needs an entry in CRATE_REPO_LICENCES."""
    name = dist.metadata["Name"]
    boms = cargo_sboms(dist)
    if not boms:
        if name in CARGO_LOCKS:
            fail(f"{name} {dist.version} has no SBOM to list its crates, though CARGO_LOCKS pins it")
        return 0
    if name not in CARGO_LOCKS or CARGO_LOCKS[name][0] != dist.version:
        fail(f"the app bundles {name} {dist.version}, whose Rust extension compiles in crates, but "
             f"CARGO_LOCKS in packaging/bundle_licences.py does not pin its Cargo.lock at that "
             f"version. Update it (see AGENTS.md).")
    _, url, sha256 = CARGO_LOCKS[name]
    lock = {(p["name"], p["version"]): p
            for p in tomllib.loads(fetch(url, sha256)[1].decode())["package"]}
    components = sorted({(c["name"], c["version"]): c for bom in boms
                         for c in bom.get("components", [])}.values(),
                        key=lambda c: (c["name"], c["version"]))
    listing, linked, unlicensed = [], set(), []
    for comp in components:
        if comp.get("scope") == "excluded":
            continue
        key = f"{comp['name']} {comp['version']}"
        licence = " AND ".join(entry.get("expression") or entry.get("license", {}).get("id")
                               or entry.get("license", {}).get("name", "")
                               for entry in comp.get("licenses", []))
        linked.add(key.replace(" ", "-"))
        if "download_url=file://" in comp["purl"]:
            listing.append(f"{key}: {licence}, part of the {name} source")
            continue
        checksum = next((h["content"] for h in comp.get("hashes", []) if h["alg"] == "SHA-256"),
                        None)
        locked = lock.get((comp["name"], comp["version"]), {})
        if (comp["purl"] != f"pkg:cargo/{comp['name']}@{comp['version']}"
                or locked.get("source") != CRATES_IO or locked.get("checksum") != checksum):
            fail(f"{name}'s SBOM lists {comp['purl']}, which its Cargo.lock does not pin as a "
                 f"crates.io crate with the same checksum")
        source = crate(comp["name"], comp["version"])
        path, _ = fetch(source, checksum)
        out = folder / "crates" / key.replace(" ", "-")
        out.mkdir(parents=True)
        vcs = crate_notices(key, path, out, used)
        if key in CRATE_REPO_LICENCES:
            used.add(key)
            commit, files = CRATE_REPO_LICENCES[key]
            if (vcs or {}).get("git", {}).get("sha1") != commit:
                fail(f"{key} was not packaged from {commit}, which CRATE_REPO_LICENCES names")
            for url, sha256, ship in files:
                (out / ship).write_bytes(fetch(url, sha256)[1])
        if not any(out.iterdir()):
            unlicensed.append(key)
        listing.append(f"{key}: {licence}, {source}")
    if unlicensed:
        fail(f"these crates in {name} {dist.version} package no licence file: {', '.join(unlicensed)}. "
             f"Add each to CRATE_REPO_LICENCES in packaging/bundle_licences.py (see AGENTS.md).")
    unlisted = set()
    for f in dist.files or []:
        if f.suffix == ".so":
            binary = Path(dist.locate_file(f)).read_bytes()
            if b"/git/checkouts/" in binary:
                unlisted.add(f"{f}: a crate from a git repository")
            for registry, directory in re.findall(rb"/registry/src/([^/\0]+)/([^/\0]+)/", binary):
                if not registry.startswith(b"index.crates.io-") or directory.decode() not in linked:
                    unlisted.add(f"{f}: {registry.decode()}/{directory.decode()}")
    if unlisted:
        fail(f"{name}'s binary has code from crates its SBOM does not list:\n  "
             + "\n  ".join(sorted(unlisted)))
    (folder / "crates.txt").write_text(
        f"The Rust crates compiled into {name} {dist.version}'s extension module, as the SBOM in\n"
        f"its wheel lists them, with the licence each declares and where its source is. Their\n"
        f"licence files and notices are in crates/<name>-<version>. The SBOM covers every\n"
        f"platform, so a few of these (Windows APIs, procedural macros) are not in the macOS app.\n\n"
        + "\n".join(listing) + "\n")
    return len(listing)


def venv_distributions():
    return {dist.metadata["Name"]: dist for dist in importlib.metadata.distributions(
        path=[str(p) for p in VENV.glob("lib/python*/site-packages")])}


def collect(analysis):
    """Trace every file the Analysis bundles, write the notices to OUT, and return them as
    (destination, source, "DATA") entries for the spec to add to analysis.datas."""
    dists = venv_distributions()
    owner = {os.path.realpath(dist.locate_file(f)): dist
             for dist in dists.values() for f in dist.files or []}
    base = os.path.realpath(sys.base_prefix) + os.sep
    root, venv = str(ROOT) + os.sep, str(VENV) + os.sep
    bundled, unknown = {}, []
    for dest, src, kind in analysis.pure + analysis.binaries + analysis.datas + analysis.scripts:
        if kind == "SYMLINK" or not src or not os.path.isfile(src):
            continue
        path = os.path.realpath(src)
        dist = owner.get(path)
        if dist is not None:
            bundled[dist.metadata["Name"]] = dist
        elif path.startswith(base):
            bundled["Python"] = None
        elif path.startswith(root) and not path.startswith(venv):
            continue   # Take Picker itself, the ffmpeg build and the licences already in the spec
        else:
            unknown.append(f"{dest} ({src})")
    if unknown:
        fail("these bundled files come from no distribution in the app venv, nor Python, nor this "
             "repository, so their licence is unknown:\n  " + "\n  ".join(sorted(unknown)))
    # The bootloader, Take Picker's executable, is PyInstaller's own
    bundled["pyinstaller"] = dists["pyinstaller"]

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    index, missing, used = [], [], set()
    for name in sorted(bundled, key=str.lower):
        dist = bundled[name]
        if name in COVERED:
            index.append(f"{name} {dist.version}: see {COVERED[name]}")
            continue
        folder = OUT / name
        folder.mkdir()
        crate_count = 0
        if dist is None:   # Python itself
            shutil.copyfile(Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}."
                            f"{sys.version_info.minor}" / "LICENSE.txt", folder / "LICENSE.txt")
            version, licence = platform.python_version(), ""
        else:
            if not dist_licences(dist, folder) and name not in UPSTREAM:
                missing.append(f"{name} {dist.version}")
            version, licence = dist.version, licence_of(dist)
            crate_count = crates(dist, folder, used)
        if name in UPSTREAM:
            upstream(name, version, folder)
        index.append(f"{name} {version}: {licence + ', ' if licence else ''}see {name}"
                     + (f", and {name}/crates.txt for the {crate_count} Rust crates it compiles in"
                        if crate_count else ""))
    if missing:
        fail(f"the app bundles {', '.join(missing)}, with no licence file. Add each one's upstream "
             f"licence to UPSTREAM in packaging/bundle_licences.py (see AGENTS.md).")
    unused = (set(UPSTREAM) | set(CARGO_LOCKS)) - set(bundled)
    unused |= (set(CRATE_SOURCE_NOTICES) | set(CRATE_REPO_LICENCES)) - used
    if unused:
        fail(f"packaging/bundle_licences.py pins notices for {', '.join(sorted(unused))}, which the "
             f"app no longer bundles")
    (OUT / "INDEX.txt").write_text(
        "Third-party software in Take Picker.app: each component, its version, the licence its\n"
        "package metadata declares, and the folder here with its licence texts and notices, which\n"
        "are what count. ffmpeg and PyAV's libraries are covered in ffmpeg and PyAV.\n\n"
        + "\n".join(index) + "\n")
    print(f"bundle_licences: notices for {len(bundled)} components in {OUT}")
    return [(str(Path("licences") / p.relative_to(OUT)), str(p), "DATA")
            for p in sorted(OUT.rglob("*")) if p.is_file()]
