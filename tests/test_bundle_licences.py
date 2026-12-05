import hashlib
import importlib.metadata
import importlib.util
import io
import json
import tarfile
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "bundle_licences", Path(__file__).parent.parent / "packaging" / "bundle_licences.py")
bl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bl)

REGISTRY = "/home/ci/.cargo/registry/src/index.crates.io-1949cf8c6b5b557f/"


def crate_archive(top, files):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(f"{top}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


@pytest.fixture
def wheel(tmp_path, monkeypatch):
    """A wheel with a Rust extension: an SBOM, a binary, a Cargo.lock and the crates it names.
    Returns a function that builds its distribution, given changes to its parts."""
    served = {}

    def serve(url, data):
        served[url] = data
        return hashlib.sha256(data).hexdigest()

    def fetch(url, sha256):
        assert hashlib.sha256(served[url]).hexdigest() == sha256
        path = tmp_path / hashlib.sha256(url.encode()).hexdigest()
        path.write_bytes(served[url])
        return path, served[url]

    monkeypatch.setattr(bl, "fetch", fetch)

    def build(binary_names=("good-1.0.0",), lock_checksum=None, repo_licences=True, extra={}):
        good = serve(bl.crate("good", "1.0.0"), crate_archive("good-1.0.0", {
            "LICENSE-MIT": b"MIT text", "src/license.rs": b"code", "src/lib.rs": b"code", **extra}))
        bare = serve(bl.crate("bare", "2.0.0"), crate_archive("bare-2.0.0", {
            ".cargo_vcs_info.json": b'{"git": {"sha1": "abc123"}}', "src/lib.rs": b"code"}))
        lock = serve("lock", "".join(
            f'[[package]]\nname = "{n}"\nversion = "{v}"\nsource = "{bl.CRATES_IO}"\n'
            f'checksum = "{c}"\n\n'
            for n, v, c in (("good", "1.0.0", lock_checksum or good), ("bare", "2.0.0", bare))).encode())
        licence = serve("bare-licence", b"bare's licence")
        monkeypatch.setattr(bl, "CARGO_LOCKS", {"rusty": ("1.0", "lock", lock)})
        monkeypatch.setattr(bl, "CRATE_SOURCE_NOTICES", {})
        monkeypatch.setattr(bl, "CRATE_REPO_LICENCES", {
            "bare 2.0.0": ("abc123", [("bare-licence", licence, "LICENSE")])} if repo_licences else {})

        def component(name, version, checksum=None, scope="required", purl=None):
            return {"name": name, "version": version, "scope": scope,
                    "purl": purl or f"pkg:cargo/{name}@{version}",
                    "licenses": [{"expression": "MIT"}],
                    "hashes": [{"alg": "SHA-256", "content": checksum}] if checksum else []}
        bom = {"metadata": {"tools": [{"name": "cargo-cyclonedx"}]}, "components": [
            component("good", "1.0.0", good), component("bare", "2.0.0", bare),
            component("helper", "0.1.0", scope="excluded"),
            component("own", "1.0.0", purl="pkg:cargo/own@1.0.0?download_url=file:///ci/own")]}
        site = tmp_path / "site"
        info = site / "rusty-1.0.dist-info"
        (info / "sboms").mkdir(parents=True)
        (site / "rusty").mkdir()
        (info / "METADATA").write_text("Metadata-Version: 2.4\nName: rusty\nVersion: 1.0\n")
        (info / "sboms" / "rusty.cyclonedx.json").write_text(json.dumps(bom))
        (site / "rusty" / "ext.abi3.so").write_bytes(b"\0".join(
            f"{REGISTRY}{name}/src/lib.rs".encode() for name in binary_names))
        (info / "RECORD").write_text("rusty-1.0.dist-info/METADATA,,\n"
                                     "rusty-1.0.dist-info/sboms/rusty.cyclonedx.json,,\n"
                                     "rusty/ext.abi3.so,,\n")
        return next(importlib.metadata.distributions(path=[str(site)]))

    return build


def test_crates_ship_their_licence_files_and_list_their_sources(wheel, tmp_path):
    folder, used = tmp_path / "out", set()
    assert bl.crates(wheel(), folder, used) == 3   # the build-time crate is left out
    assert (folder / "crates" / "good-1.0.0" / "LICENSE-MIT").read_bytes() == b"MIT text"
    assert not (folder / "crates" / "good-1.0.0" / "src").exists()   # license.rs is code
    assert (folder / "crates" / "bare-2.0.0" / "LICENSE").read_bytes() == b"bare's licence"
    assert used == {"bare 2.0.0"}
    listing = (folder / "crates.txt").read_text()
    assert f"good 1.0.0: MIT, {bl.crate('good', '1.0.0')}" in listing
    assert "own 1.0.0: MIT, part of the rusty source" in listing
    assert "helper" not in listing


def test_crates_fail_when_the_binary_names_a_crate_the_sbom_does_not(wheel, tmp_path):
    with pytest.raises(SystemExit, match="other-3.0.0"):
        bl.crates(wheel(binary_names=("good-1.0.0", "other-3.0.0")), tmp_path / "out", set())


def test_crates_fail_when_the_lock_disagrees_with_the_sbom(wheel, tmp_path):
    with pytest.raises(SystemExit, match="does not pin"):
        bl.crates(wheel(lock_checksum="0" * 64), tmp_path / "out", set())


@pytest.mark.parametrize("name", ["/tmp/LICENSE", "../LICENSE", "src/./LICENSE"])
def test_crates_refuse_a_licence_file_outside_the_crate(wheel, tmp_path, name):
    with pytest.raises(SystemExit, match="outside"):
        bl.crates(wheel(extra={name: b"text"}), tmp_path / "out", set())


def test_crates_fail_on_a_crate_with_no_licence_file_and_no_pin(wheel, tmp_path):
    with pytest.raises(SystemExit, match="bare 2.0.0"):
        bl.crates(wheel(repo_licences=False), tmp_path / "out", set())
