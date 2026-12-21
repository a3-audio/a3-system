"""ci/build_line.py: build one package line's .debs from the umbrella's pins.

Run with:  python3 -m unittest discover -s tests
"""

import contextlib
import io
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from ci import build_line  # noqa: E402

UMBRELLA = Path("/umbrella")
SHA = {
    "a3-core": "c" * 40, "a3-tunes": "1" * 40, "a3-stemdeck": "d" * 40, "a3-mixer": "e" * 40,
    "a3-motion": "a" * 40, "analyzer-in-core": "b" * 40, "ui-in-motion": "f" * 40,
    "ui-in-mixer": "7" * 40,
    "umbrella": "9" * 40,
}
BUILD_DEPENDS = "libasound2-dev\nlibx11-dev\npython3\ndpkg-dev\n"


class FakeGit:
    """Answers git ls-tree / git show for an umbrella whose a3-motion and
    a3-mixer pin a ui each and whose a3-core pins the beat-analyzer."""

    def __init__(self):
        self.calls = []

    def __call__(self, command):
        self.calls.append(list(command))
        if command[0] != "git":
            raise AssertionError(f"unexpected command {command}")
        folder, *git_args = command[2:] if command[1] == "-C" else (None, *command[1:])
        if git_args[0] == "show":
            return BUILD_DEPENDS
        if git_args == ["rev-parse", "--verify", "HEAD^{commit}"] and folder == str(UMBRELLA):
            return SHA["umbrella"] + "\n"
        assert git_args[0] == "ls-tree", git_args
        rev, path = git_args[1], git_args[2]
        if folder == str(UMBRELLA) and path in ("a3-core", "a3-stemdeck", "a3-mixer", "a3-motion", "a3-tunes"):
            return f"160000 commit {SHA[path]}\t{path}\n"
        nested = {("a3-motion", "a3-motion-ui"): "ui-in-motion", ("a3-mixer", "a3-mixer-ui"): "ui-in-mixer",
                  ("a3-core", "a3-beat-analyzer"): "analyzer-in-core"}
        for (parent, inner), key in nested.items():
            if folder == str(UMBRELLA / parent) and rev == SHA[parent] and path == inner:
                return f"160000 commit {SHA[key]}\t{inner}\n"
        return ""  # the umbrella's tree stops at its own submodules


def line(arch="amd64", paths=("a3-core", "a3-stemdeck")):
    return {"arch": arch, "builds": [{"path": p, "recipes": ["packaging"]} for p in paths]}


def commands(line_, git=None):
    return build_line.build_commands(line_, UMBRELLA, Path("/out"), Path("/cache"),
                                     Path("/juce"), 2, run=git or FakeGit())


class Commands(unittest.TestCase):
    def test_each_submodule_is_built_at_the_umbrellas_pin(self):
        built = commands(line(paths=("a3-core", "a3-stemdeck", "a3-mixer")))
        self.assertEqual(built[0], [
            "python3", "-I", "/umbrella/installer/package.py", "/umbrella/a3-core",
            "--rev", SHA["a3-core"], "--out", "/out", "--cache", "/cache",
            "--juce", "/juce", "--jobs", "2", "--recipe", "packaging"])
        self.assertEqual([c[5] for c in built], [SHA["a3-core"], SHA["a3-stemdeck"], SHA["a3-mixer"]])

    def test_a_nested_submodule_is_built_at_its_parents_pin(self):
        built = commands(line(paths=("a3-motion/a3-motion-ui", "a3-mixer/a3-mixer-ui", "a3-core/a3-beat-analyzer")))
        self.assertEqual([b[3] for b in built], ["/umbrella/a3-motion/a3-motion-ui", "/umbrella/a3-mixer/a3-mixer-ui",
                                                 "/umbrella/a3-core/a3-beat-analyzer"])
        self.assertEqual([b[5] for b in built],
                         [SHA["ui-in-motion"], SHA["ui-in-mixer"], SHA["analyzer-in-core"]])

    def test_a_repo_with_two_recipes_yields_two_debs(self):
        two = {"arch": "amd64", "builds": [
            {"path": "a3-core", "recipes": ["packaging/app", "packaging"]}]}
        built = commands(two)
        self.assertEqual(len(built), 2)
        self.assertEqual([c[-1] for c in built], ["packaging/app", "packaging"])
        self.assertEqual({c[3] for c in built}, {"/umbrella/a3-core"})
        self.assertEqual({c[5] for c in built}, {SHA["a3-core"]})

    def test_the_umbrella_itself_is_built_at_its_own_commit_without_submodules(self):
        """a3-update's recipe is the umbrella's own (update/packaging)."""
        own = {"arch": "amd64", "builds": [{"path": ".", "recipes": ["update/packaging"]}]}
        built = commands(own)
        self.assertEqual(built, [[
            "python3", "-I", "/umbrella/installer/package.py", "/umbrella",
            "--rev", SHA["umbrella"], "--out", "/cache/umbrella-debs", "--cache", "/cache",
            "--juce", "/juce", "--jobs", "2", "--recipe", "update/packaging",
            "--without-submodules"]])

    def test_the_umbrellas_deb_is_built_outside_the_checkout_and_collected(self):
        """package.py writes nowhere in the repo it builds, and the line's out
        folder is in the umbrella's workspace: the deb is copied over after."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            out, elsewhere = tmp / "out", tmp / "cache" / "umbrella-debs"
            out.mkdir()
            elsewhere.mkdir(parents=True)
            (out / "stemdeck_1_amd64.deb").write_bytes(b"s")
            (elsewhere / "a3-update_1_all.deb").write_bytes(b"u")
            collected = build_line.collect([str(out / "stemdeck_1_amd64.deb"),
                                            str(elsewhere / "a3-update_1_all.deb")], out)
            self.assertEqual([str(out / "stemdeck_1_amd64.deb"), str(out / "a3-update_1_all.deb")],
                             collected)
            self.assertEqual(b"u", (out / "a3-update_1_all.deb").read_bytes())

    def test_a_path_that_is_no_submodule_is_refused(self):
        with self.assertRaisesRegex(build_line.BuildLineError, "nowhere"):
            commands(line(paths=("nowhere",)))


class Main(unittest.TestCase):
    def run_main(self, argv, run, fields=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()) as err:
            code = build_line.main(argv, run=run, collect=lambda debs, _out: debs)
        return code, out.getvalue(), err.getvalue()

    def test_an_unknown_suite_is_refused_with_the_known_ones(self):
        code, _, err = self.run_main(["bookworm"], FakeGit())
        self.assertEqual(code, 1)
        self.assertIn("bookworm", err)
        self.assertIn("forky", err)
        self.assertIn("trixie", err)

    def fake_builder(self, architecture):
        git = FakeGit()

        def run(command):
            if command[0] == "python3":
                return f"progress\n/out/{Path(command[3]).name}_1.0_amd64.deb\n"
            if command[0] == "dpkg-deb":
                return architecture + "\n"
            return git(command)
        return run

    def test_the_debs_are_printed_one_per_line(self):
        code, out, _ = self.run_main(["trixie", "--repo", str(UMBRELLA)],
                                     self.fake_builder("arm64"))
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[1], "/out/a3-stemdeck_1.0_amd64.deb")
        self.assertEqual(len(out.splitlines()), 6)

    def test_every_deb_of_a_two_recipe_repo_is_architecture_checked(self):
        code, out, err = self.run_main(["forky", "--repo", str(UMBRELLA)],
                                       self.fake_builder("amd64"))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(out.splitlines()), 8)

    def test_the_second_recipe_failing_names_the_repo_and_recipe(self):
        git = FakeGit()

        def run(command):
            if command[0] == "python3" and command[-1] == "packaging" and "a3-core" in command[3]:
                raise build_line.BuildLineError("boom")
            if command[0] == "python3":
                return f"/out/{Path(command[3]).name}_{command[-1].replace('/', '-')}.deb\n"
            if command[0] == "dpkg-deb":
                return "amd64\n"
            return git(command)
        code, _, err = self.run_main(["forky", "--repo", str(UMBRELLA)], run)
        self.assertEqual(code, 1)
        self.assertIn("a3-core (packaging)", err)

    def test_every_line_builds_a3_update(self):
        for suite, line_ in build_line.load_lines().items():
            with self.subTest(suite=suite):
                self.assertIn({"path": ".", "recipes": ["update/packaging"]}, line_["builds"])

    def test_trixie_builds_the_program_package_only(self):
        lines = build_line.load_lines()
        core = [b for b in lines["trixie"]["builds"] if b["path"] == "a3-core"]
        self.assertEqual(core, [{"path": "a3-core", "recipes": ["packaging/app"]}])
        forky = [b for b in lines["forky"]["builds"] if b["path"] == "a3-core"]
        self.assertEqual(forky, [{"path": "a3-core", "recipes": ["packaging/app", "packaging"]}])

    def test_forky_builds_a3_tunes_and_trixie_does_not(self):
        lines = build_line.load_lines()
        self.assertIn({"path": "a3-tunes", "recipes": ["packaging"]}, lines["forky"]["builds"])
        self.assertNotIn("a3-tunes", [b["path"] for b in lines["trixie"]["builds"]])

    def test_a3_tunes_is_built_at_the_umbrellas_pin(self):
        built = commands(line(paths=("a3-tunes",)))
        self.assertEqual(built[0][3], "/umbrella/a3-tunes")
        self.assertEqual(built[0][5], SHA["a3-tunes"])

    def test_a_deb_whose_architecture_differs_from_the_line_stops_the_build(self):
        code, out, err = self.run_main(["forky", "--repo", str(UMBRELLA)],
                                       self.fake_builder("arm64"))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("a3-core (packaging/app)", err)
        self.assertIn("arm64", err)


class EveryPathHasItsRole(unittest.TestCase):
    def test_every_built_path_but_the_umbrella_names_the_role_that_builds_it(self):
        """A path missing here builds without its role's packages, and the CI
        image lacks them (the desk and the analyzer moved on 2026-10-31)."""
        for suite, line in build_line.load_lines().items():
            for build in line["builds"]:
                if build["path"] != build_line.UMBRELLA_PATH:
                    self.assertIn(build["path"], 
                                  set(build_line.ROLE_OF_PATH) | set(build_line.EXTRA_BUILD_PACKAGES), suite)


class BuildDepends(unittest.TestCase):
    def forky_depends(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(build_line.main(["forky", "--build-depends"]), 0)
        return out.getvalue().splitlines()

    def test_build_depends_cover_a3_cores_build_depends_file(self):
        git = FakeGit()
        pinned = git(["git", "-C", str(UMBRELLA / "a3-core"), "show",
                      f"{SHA['a3-core']}:packaging/build-depends"]).split()
        self.assertGreater(len(pinned), 0)
        self.assertLessEqual(set(pinned), set(self.forky_depends()))

    @unittest.skipUnless(Path("/home/aaa/a3-system/a3-core/packaging/build-depends").exists(),
                         "needs the main checkout's a3-core")
    def test_build_depends_cover_the_real_a3_core_file(self):
        real = Path("/home/aaa/a3-system/a3-core/packaging/build-depends").read_text().split()
        self.assertLessEqual(set(real), set(self.forky_depends()))

    def test_build_depends_are_sorted_and_unique(self):
        names = self.forky_depends()
        self.assertEqual(names, sorted(set(names)))

    def test_build_depends_work_when_run_as_a_script(self):
        done = subprocess.run([sys.executable, str(REPO / "ci" / "build_line.py"),
                               "trixie", "--build-depends"],
                              capture_output=True, text=True, cwd="/")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("ccache", done.stdout.split())

    def depends_of(self, paths):
        sys.path.insert(0, str(REPO))
        return build_line.build_depends(line(paths=paths))

    def test_a_line_with_a3_tunes_gets_its_extra_build_packages(self):
        needed = self.depends_of(("a3-tunes",))
        for name in ("libgtest-dev", "libjack-jackd2-dev", "libavformat-dev",
                     "libasound2-dev", "zlib1g-dev"):
            self.assertIn(name, needed)
        self.assertEqual(needed, sorted(set(needed)))

    def test_a3_tunes_builds_against_the_openssl_libcurl(self):
        needed = self.depends_of(("a3-tunes",))
        self.assertIn("libcurl4-openssl-dev", needed)
        self.assertNotIn("libcurl4-gnutls-dev", needed)

    def test_a3_tunes_builds_against_rubber_band(self):
        """The GUI's decks (a3-deck) key-lock through Rubber Band: pkg-config rubberband."""
        self.assertIn("librubberband-dev", self.depends_of(("a3-tunes",)))

    def test_a3_tunes_builds_against_fftw_for_the_key_detector(self):
        """a3-analysis builds libkeyfinder statically; it links FFTW's libfftw3.a from libfftw3-dev."""
        self.assertIn("libfftw3-dev", self.depends_of(("a3-tunes",)))

    def test_a_line_without_a3_tunes_does_not(self):
        needed = self.depends_of(("a3-mixer/a3-mixer-ui",))
        self.assertNotIn("libgtest-dev", needed)
        self.assertNotIn("libavformat-dev", needed)
        self.assertNotIn("libcurl4-openssl-dev", needed)

    def test_forky_needs_the_tunes_libs_and_trixie_does_not(self):
        lines = build_line.load_lines()
        self.assertIn("libgtest-dev", build_line.build_depends(lines["forky"]))
        self.assertNotIn("libgtest-dev", build_line.build_depends(lines["trixie"]))

    def test_build_depends_include_the_ci_tools(self):
        self.assertLessEqual(set(build_line.CI_TOOLS), set(self.forky_depends()))


if __name__ == "__main__":
    unittest.main()
