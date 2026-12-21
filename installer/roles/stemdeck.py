"""StemDeck, on the Core or on a machine of its own, as the Debian package
`stemdeck` (2026-10-07).

The package is built from the pinned commit by installer/package.py into
~/.cache/a3-build and ~/a3-debs -- never in the checkout, whose build-make the
old unit started, so a rebuild can no longer leave the service without an
executable -- then installed with apt and held, like a3-core. The package
carries the unit (/usr/lib/systemd/user/stemdeck.service) and its runtime
dependencies, among them pipewire-jack. On a machine without the Core
qjackctl-stemdeck.service still comes from StemDeck's repository into
~/.config, naming the packaged patchbay; with the Core it is taken away: the
Core's own wiring takes over.

The stem library is asked for and handed to StemDeck as stemFolder in its
own settings file, a JUCE PropertiesFile (Source/MainComponent.cpp). StemDeck
writes that file when it quits, so it is stopped before the file is changed.
"""

import xml.etree.ElementTree as ET
from pathlib import Path

from . import apppackage
from .base import (JUCE_PACKAGES, SCREEN_PACKAGES, Role, RoleError, ensure_juce,
                   enable_and_restart, install_user_unit,
                   remove_files, systemctl_user)
from .updater import install_updater

# The umbrella's path, the repository's name since 2026-10-31 (a3-audio/a3-stemdeck);
# the package and the role keep the name stemdeck.
SOURCE = "a3-stemdeck"
UNIT = "stemdeck.service"
# Not qjackctl.service: an older Core's, and a machine that becomes a Core
# would have one file for two owners.
PATCHBAY_UNIT = "qjackctl-stemdeck.service"
SETTINGS_FILE = Path(".config/StemDeck/StemDeck.settings")
STEM_FOLDER = "stemFolder"
XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>'
PACKAGE = "stemdeck"
APP = apppackage.AppPackage(PACKAGE, UNIT)


def settings_path(ctx):
    return ctx.home / SETTINGS_FILE


def stem_folder_in(text):
    """The stemFolder a settings file names, or None."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    for value in root.findall("VALUE"):
        if value.get("name") == STEM_FOLDER:
            return value.get("val") or None
    return None


def with_stem_folder(text, folder):
    """The settings file `text` (None: there is none yet) with stemFolder set
    to `folder` and every other VALUE as it was."""
    if text is None:
        root = ET.Element("PROPERTIES")
    else:
        try:
            root = ET.fromstring(text)
        except ET.ParseError as error:
            raise RoleError(f"{SETTINGS_FILE} is not readable XML ({error}); "
                            "check it by hand, the installer does not change it like this.")
    entry = next((v for v in root.findall("VALUE") if v.get("name") == STEM_FOLDER), None)
    if entry is None:
        entry = ET.Element("VALUE", {"name": STEM_FOLDER})
        root.insert(0, entry)
    entry.set("val", str(folder))
    ET.indent(root, space="  ")
    return f"{XML_DECLARATION}\n\n{ET.tostring(root, encoding='unicode')}\n"


def stemdeck_library(ctx):
    """The stemFolder StemDeck uses now, or None when its settings name no
    usable one: no file, no entry, or a relative path StemDeck ignores."""
    path = settings_path(ctx)
    found = stem_folder_in(path.read_text()) if path.is_file() else None
    return found if found and Path(found).is_absolute() else None


def absolute_folder(ctx, answer):
    """StemDeck takes an absolute stemFolder only; ~ and relative answers are
    the user's home."""
    answer = answer.strip()
    if answer == "~" or answer.startswith("~/"):
        answer = str(ctx.home) + answer[1:]
    return str(ctx.home / answer) if not Path(answer).is_absolute() else answer


class StemDeck(Role):
    name = "stemdeck"
    label = "StemDeck (stem player)"
    submodules = (SOURCE,)
    # The patchbay unit, installed when the Core is not on this machine.
    config_submodules = (SOURCE,)
    # Raspberry Pi OS: a Pi 5 builds and plays a deck (a3motionV02, 2026-10-28).
    platforms = ("debian", "raspios")
    # without the Core, PATCHBAY_UNIT runs QjackCtl with StemDeck's patchbay
    # (the runtime tools of stemdeck.service are the package's Depends)
    packages = SCREEN_PACKAGES + ("qjackctl",)
    build_packages = JUCE_PACKAGES + (
        "libflac-dev", "libvorbis-dev", "libogg-dev", "libjack-jackd2-dev",
        # key lock: Rubber Band's time stretcher
        "librubberband-dev",
        # NI Stems (.stem.mp4): FFmpeg's demuxer and decoders
        "libavcodec-dev", "libavformat-dev", "libavutil-dev",
        # a3-mkv-format (.a3mkv) checks for it when it configures; StemDeck does not link it
        "libswresample-dev",
        # a3-analysis's key detector: libkeyfinder (its nested submodule, checked out
        # recursively) links FFTW statically from libfftw3.a
        "libfftw3-dev")
    needs_screen = True

    def configure(self, ctx):
        """StemDeck's own choice wins: the DJ may have changed the folder in
        StemDeck since the last install. Without anyone to ask, the stored
        answer is only used where StemDeck names no folder."""
        s, ask = ctx.settings, ctx.prompter
        now, stored = stemdeck_library(ctx), s.get("stemdeck", "library")
        default = now or stored or str(ctx.home / "stems")
        if ask.interactive:
            answer = ask.text("Where is StemDeck's stem library "
                              "(Artist/Album/Sets)?", default) or default
        else:
            answer = default
            if now and stored and absolute_folder(ctx, stored) != now:
                ctx.runner.log(f"Stem library: {stored} from the settings "
                               f"not taken over, StemDeck uses {now}.")
        s.set("stemdeck", "library", absolute_folder(ctx, answer))

    def install(self, ctx):
        install_package(ctx)

        units = ctx.repo / SOURCE / ".config" / "systemd" / "user"
        if "core" not in ctx.settings.roles():
            install_user_unit(ctx, units / PATCHBAY_UNIT)
            enable_and_restart(ctx, PATCHBAY_UNIT)
        else:
            _remove_patchbay_unit(ctx)
        self._hand_over_library(ctx)
        enable_and_restart(ctx, UNIT)
        apppackage.check_packaged_unit_wins(ctx, APP)
        install_updater(ctx)

    def _hand_over_library(self, ctx):
        """The library folder made if missing and written into StemDeck's
        settings, unless StemDeck uses it already: then nothing is stopped
        or written. StemDeck is stopped first: it writes the file when it
        quits and would put the old folder back."""
        run = ctx.runner
        now = stemdeck_library(ctx)
        folder = Path(ctx.settings.get("stemdeck", "library")
                      or now or ctx.home / "stems")
        if now == str(folder):
            run.log(f"Stem library: StemDeck already uses {folder}.")
            return
        path = settings_path(ctx)
        # check=False: on the first install there is no unit to stop yet.
        systemctl_user(ctx, "stop", UNIT, check=False)
        try:
            text = with_stem_folder(path.read_text() if path.is_file() else None, folder)
        except RoleError:
            # The file stays as it is, and StemDeck runs on with it.
            systemctl_user(ctx, "start", UNIT, check=False)
            raise
        if not folder.is_dir():
            run.log(f"# Stem library {folder} is missing, creating it.")
        run.log(f"Stem library: {folder}, entered in {path} ({STEM_FOLDER}).")
        if run.dry_run:
            return
        folder.mkdir(parents=True, exist_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    stays = ("the build cache ~/.cache/a3-build/stemdeck and the packages in ~/a3-debs",
             "library, sessions, recordings and stems")

    def leaving_units(self, ctx):
        # A hand unit is the service that runs; it is not ours to stop.
        return [PATCHBAY_UNIT] if apppackage.hand_made_unit(ctx, APP) else [UNIT, PATCHBAY_UNIT]

    def leaving_files(self, ctx):
        """The patchbay unit the installer put into ~/.config; stemdeck.service is the package's."""
        return [ctx.user_units / PATCHBAY_UNIT]

    def leaving_kept(self, ctx):
        hand = apppackage.hand_made_unit(ctx, APP)
        return [hand] if hand else []

    def leaving_packages(self, ctx):
        return [PACKAGE]

    def uninstall(self, ctx):
        super().uninstall(ctx)
        if not package_is_installed(ctx):
            return
        apppackage.remove(ctx, APP)


def install_package(ctx):
    """The stemdeck package -- the archive's, or built from the pinned commit --
    installed and held: what this role and deck-host both start from."""
    juce = ensure_juce(ctx) if ctx.from_source else None
    apppackage.refuse_shadowing_leftovers(ctx, APP)
    commit = pinned_commit(ctx) if ctx.from_source else None
    what = apppackage.obtain(ctx, APP, ctx.repo / SOURCE, commit, juce)
    apppackage.install(ctx, APP, what)


def _remove_patchbay_unit(ctx):
    """A machine that becomes a Core: StemDeck's QjackCtl goes, the Core's
    own wiring takes over."""
    target = ctx.user_units / PATCHBAY_UNIT
    if not target.is_file():
        return
    systemctl_user(ctx, "disable", "--now", PATCHBAY_UNIT, check=False)
    remove_files(ctx, [target])
    systemctl_user(ctx, "daemon-reload")


def pinned_commit(ctx):
    """The commit the umbrella pins for StemDeck -- the release's, whatever the
    submodule's working copy holds."""
    return apppackage.pinned_commit(ctx, SOURCE)


def package_is_installed(ctx):
    from ..leave import package_installed  # leave imports the roles
    return package_installed(PACKAGE)
