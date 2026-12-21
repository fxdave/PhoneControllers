"""The phone as a VR headset. The page sends the phone's orientation, which goes to the "remote"
headset of Monado, the OpenXR runtime VR games draw for. Monado (with patches/monado-stream-file
.patch) puts the finished pictures in a shared file, and vr_stream.py sends them to the phone."""

import asyncio
import contextlib
import json
import math
import os
import re
import shlex
import shutil
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MONADO_ADDRESS = ("127.0.0.1", 4242)
MONADO_READY = b"service has started"
EYE_HEIGHT = 1.6
# How often to look whether a game is drawing, and to log how the video does, in seconds.
PLAYING_INTERVAL = 0.5
GAME_LAUNCHER = "vr-game"  # in this app's data folder
# The OpenXR runtime library games load, when this app brings its own Monado (the AppImage).
BUNDLED_RUNTIME = ROOT / "openxr" / "libopenxr_monado.so"
BROWSER = "vr-browser"  # Chrome, made to find the headset (shell.nix)
# How long the browser waits for the headset to be switched on, in seconds.
BROWSER_PATIENCE = 20
STATS_INTERVAL = 20
READY = "Ready. Start a VR game or the 3D demo."
DEMO = "xrgears"

# struct stream_header and stream_slot of the patch: magic, width, height, stride, slots, slot size,
# count, and for each slot number, time, orientation and position.
PICTURES = struct.Struct("<Q4IQQ")
PICTURE = struct.Struct("<Qq4f3f4x")
PICTURES_MAGIC = 0x315445534b485056
PICTURES_OFFSET = 4096

# struct r_remote_data of Monado 25.1 (src/xrt/drivers/remote/r_interface.h).
_HEADER = b"mndrmt3\0"
_VIEWS = struct.Struct("<4f7fI")
_HEAD = struct.Struct("<7f4B")
_CONTROLLER = struct.Struct("<7f3f3f5f3f2f1f2f16B")
PACKET_SIZE = len(_HEADER) + 2 * _VIEWS.size + _HEAD.size + 2 * _CONTROLLER.size

# Text only a Monado with this app's patches (patches/) holds, and the remote headset's protocol
# this file speaks. A Monado without them starts fine but never shows the phone a picture, or
# never turns with it.
MONADO_MARKERS = {b"XRT_COMPOSITOR_STREAM_FILE": "patches/monado-stream-file.patch",
                  b"XRT_REMOTE_VIEW_DEGREES": "patches/monado-wide-view.patch",
                  _HEADER.rstrip(b"\0"): "Monado 25.1's remote headset"}
ANOTHER_PHONE = "Another phone is the headset. Leave VR there first."


def normalized(values) -> tuple[float, float, float, float]:
    x, y, z, w = (float(value) for value in values)
    length = math.sqrt(x * x + y * y + z * z + w * w)
    if not math.isfinite(length) or length < 1e-6:
        raise ValueError("not an orientation")
    return x / length, y / length, z / length, w / length


def multiply(a, b) -> tuple[float, float, float, float]:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def undo_heading(q) -> tuple[float, float, float, float]:
    """The turn around the vertical that makes q look straight ahead (-Z), keeping its tilt."""
    x, y, z, w = q
    forward_x, forward_z = -2 * (x * z + w * y), -(1 - 2 * (x * x + y * y))
    heading = math.atan2(-forward_x, -forward_z)
    return 0.0, math.sin(-heading / 2), 0.0, math.cos(-heading / 2)


def head_packet(q) -> bytes:
    identity = (0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
    views = _VIEWS.pack(*[0.0] * 4, *identity, 0) * 2
    controller = _CONTROLLER.pack(*identity, *[0.0] * 19, *[0] * 16)
    return _HEADER + views + _HEAD.pack(*q, 0.0, EYE_HEIGHT, 0.0, 0, 0, 0, 0) + controller * 2


def reachable(text: str, address: str) -> str:
    """Browsers hide their address behind a random .local name; this is where it really is."""
    return re.sub(r"[0-9a-f-]{36}\.local", address, text)


def pictures_path() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "phone-controllers-vr"


def pictures_drawn(path: Path) -> int:
    """How many pictures Monado has finished; it only draws while a game runs."""
    try:
        with path.open("rb") as file:
            header = PICTURES.unpack(file.read(PICTURES.size))
    except (OSError, struct.error):
        return 0
    return header[6] if header[0] == PICTURES_MAGIC else 0


def missing_from(service: str) -> list[str]:
    """What this monado-service lacks of MONADO_MARKERS. In the AppImage, bin/ holds a stand-in
    that starts the real program from shared/bin/."""
    found = Path(service).resolve()
    real = found.parent.parent / "shared" / "bin" / found.name
    try:
        program = (real if real.exists() else found).read_bytes()
    except OSError:
        return list(MONADO_MARKERS.values())
    return [what for marker, what in MONADO_MARKERS.items() if marker not in program]


def runtime_manifest(service: str, folder: Path) -> Path:
    """The file that tells a game where Monado's runtime library is. The AppImage's own one is
    copied to folder first: games run outside the AppImage, whose path changes every time it
    starts, and Steam's launch option has to keep working after it closes."""
    if not BUNDLED_RUNTIME.exists():
        return Path(service).resolve().parent.parent / "share/openxr/1/openxr_monado.json"
    library = folder / "openxr" / BUNDLED_RUNTIME.name
    library.parent.mkdir(parents=True, exist_ok=True)
    if not library.exists() or library.read_bytes() != BUNDLED_RUNTIME.read_bytes():
        # Moved into place, so a game that has the old one loaded keeps it.
        temporary = library.with_suffix(".tmp")
        shutil.copyfile(BUNDLED_RUNTIME, temporary)
        temporary.replace(library)
    manifest = library.parent / "openxr_monado.json"
    manifest.write_text(json.dumps({"file_format_version": "1.0.0", "runtime": {
        "name": "Monado (Phone Controllers)", "library_path": str(library)}}, indent=4))
    return manifest


def for_games(service: str, folder: Path) -> dict:
    """The environment that makes a program use Monado as its headset."""
    return dict(os.environ, XR_RUNTIME_JSON=str(runtime_manifest(service, folder)))


def write_game_launcher(path: Path, service: str | None) -> None:
    """A program to start Steam games with, so they use the phone while the headset is on. Steam
    keeps its path in the launch options, while Monado's own path changes with every update.
    Without Monado it starts the game as it is, so a launch option never keeps a game from
    starting."""
    headset = ""
    if service:
        runtime = for_games(service, path.parent)["XR_RUNTIME_JSON"]
        headset = f"""if [ -S "${{XDG_RUNTIME_DIR:-/run/user/$(id -u)}}/monado_comp_ipc" ]; then
  export XR_RUNTIME_JSON={shlex.quote(runtime)}
  # Steam runs games in a container, which has to bring the headset's files along.
  export PRESSURE_VESSEL_IMPORT_OPENXR_1_RUNTIMES=1
fi
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(f"""#!/bin/sh
# Written by Phone Controllers when it starts and each time its VR headset starts.
{headset}exec "$@"
""")
    temporary.chmod(0o755)
    temporary.replace(path)


def python() -> str:
    """This Python, to start another with. In the AppImage sys.executable names where it was
    built, which doesn't exist; there its python3 is on PATH instead."""
    if os.path.exists(sys.executable):
        return sys.executable
    return shutil.which("python3") or sys.executable


def stream_command(address: str, options: dict) -> list[str]:
    return [python(), "-m", "phonecontrollers.vr_stream", str(pictures_path()), address,
            str(options["fps"]), str(options["mbps"] * 1000), str(options["size"])]


async def finish(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), 5)
        except TimeoutError:
            process.kill()
            await process.wait()


class Headset:
    """Keeps a connection to Monado and hands it the newest orientation."""

    def __init__(self) -> None:
        self.writer: asyncio.StreamWriter | None = None
        self.center = None
        self.last = (0.0, 0.0, 0.0, 1.0)

    def turn(self, q) -> None:
        self.last = normalized(q)
        self.center = self.center or undo_heading(self.last)
        # Drop rather than queue when Monado is slow: only the newest direction matters.
        if self.writer and self.writer.transport.get_write_buffer_size() == 0:
            self.writer.write(head_packet(multiply(self.center, self.last)))

    def recenter(self) -> None:
        self.center = undo_heading(self.last)

    def seen_by_phone(self, q) -> tuple[float, float, float, float]:
        """An orientation Monado used, as the phone measured it."""
        x, y, z, w = self.center or (0.0, 0.0, 0.0, 1.0)
        return multiply((-x, -y, -z, w), q)

    async def run(self) -> None:
        try:
            while True:
                with contextlib.suppress(OSError):
                    reader, self.writer = await asyncio.open_connection(*MONADO_ADDRESS)
                    while await reader.read(4096):
                        pass
                self.disconnect()
                await asyncio.sleep(0.5)
        finally:
            self.disconnect()

    def disconnect(self) -> None:
        if self.writer:
            self.writer.close()
        self.writer = None


class Vr:
    """on_status(text) tells the desktop app how it stands."""

    def __init__(self, log, on_status, log_path: Path) -> None:
        self.log = log
        self.on_status = on_status
        self.log_path = log_path
        self.options: dict = {"enabled": False, "fps": 60, "mbps": 12, "size": 720, "view": 110}
        self.degrees = 110  # what the running Monado draws
        self.headset = Headset()
        self.text = "Off"
        self.running = False   # Monado is up
        self.playing = False   # and a game draws for it
        self.demo: asyncio.subprocess.Process | None = None
        self.browser: asyncio.subprocess.Process | None = None
        self._monado: asyncio.Task | None = None
        self._views: dict = {}    # phone -> the task that keeps its video going
        self._streams: dict = {}  # phone -> its vr_stream.py
        self._logged = 0.0
        self.wearer = None  # the phone that is the headset

    def write_launcher(self) -> None:
        write_game_launcher(self.log_path.parent / GAME_LAUNCHER, shutil.which("monado-service"))

    def status(self, text: str) -> None:
        self.text = text
        self.on_status(text)

    # ---------- Monado ----------

    async def apply(self, options: dict) -> None:
        before, self.options = self.options, options
        if any(before[key] != options[key] for key in ("fps", "mbps", "size")):
            # view() starts them again with the new numbers.
            for process in self._streams.values():
                with contextlib.suppress(ProcessLookupError):
                    process.terminate()
        if options["enabled"] and self._monado is None:
            self._monado = asyncio.create_task(self.run_monado())
        elif not options["enabled"]:
            await self.stop_monado()

    async def stop_monado(self) -> None:
        task, self._monado = self._monado, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.status("Off")

    async def run_monado(self) -> None:
        service = shutil.which("monado-service")
        if not service:
            self.status("Not installed: monado-service")
            return
        missing = await asyncio.to_thread(missing_from, service)
        if missing:
            self.status(f"{service} needs " + ", ".join(missing) + ". See the README")
            self.log(self.text)
            return
        write_game_launcher(self.log_path.parent / GAME_LAUNCHER, service)
        self.status("Starting")
        self.degrees = self.options["view"]
        env = dict(os.environ, P_OVERRIDE_ACTIVE_CONFIG="remote",
                   XRT_REMOTE_VIEW_DEGREES=str(self.degrees),
                   XRT_COMPOSITOR_STREAM_FILE=str(pictures_path()),
                   XRT_COMPOSITOR_SCALE_PERCENTAGE="100")
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        # It reads its input and stops when that closes, so it can't outlive this program.
        process = await asyncio.create_subprocess_exec(
            "monado-service", env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        link = asyncio.create_task(self.headset.run())
        watch = asyncio.create_task(self.watch_pictures())
        try:
            with self.log_path.open("wb") as log:
                while chunk := await process.stdout.readline():
                    log.write(chunk)
                    log.flush()
                    # A game that connects before this makes Monado hang.
                    if not self.running and MONADO_READY in chunk:
                        self.running = True
                        self.status(READY)
                        self.log("VR headset ready")
            code = await process.wait()
            self.status(f"Monado stopped ({code}). Details: {self.log_path}")
            self.log(self.text)
        finally:
            self.running = self.playing = False
            link.cancel()
            watch.cancel()
            if self.demo:
                await finish(self.demo)
            if process.returncode is None:
                # Closing its input stops it cleanly, its socket and files cleared away.
                process.stdin.close()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(process.wait(), 3)
            await finish(process)
            # Monado's own clean-up, for when it had to be forced to stop.
            pictures_path().unlink(missing_ok=True)

    async def watch_pictures(self) -> None:
        last = pictures_drawn(pictures_path())
        while True:
            await asyncio.sleep(PLAYING_INTERVAL)
            drawn = pictures_drawn(pictures_path())
            playing = drawn != last and self.running
            last = drawn
            if playing != self.playing:
                self.playing = playing
                self.status("A game is running" if playing else READY)

    async def toggle_demo(self) -> None:
        if self.demo and self.demo.returncode is None:
            await finish(self.demo)
            return
        service = shutil.which("monado-service")
        if not self.running or not service or not shutil.which(DEMO):
            self.log("the 3D demo needs the VR headset turned on" if shutil.which(DEMO)
                     else f"the 3D demo isn't installed ({DEMO})")
            return
        self.demo = await asyncio.create_subprocess_exec(
            DEMO, env=for_games(service, self.log_path.parent),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)

    async def open_browser(self, *arguments: str) -> None:
        """A browser for websites with VR. It stays open when the headset or this app stops, and
        pressing again opens another window."""
        launcher, service = shutil.which(BROWSER), shutil.which("monado-service")
        if not launcher or not service:
            self.log(f"the VR browser isn't installed ({BROWSER})")
            return
        deadline = time.monotonic() + BROWSER_PATIENCE
        while not self.running:
            if time.monotonic() > deadline:
                self.log("the VR browser needs the VR headset turned on")
                return
            await asyncio.sleep(0.1)
        if self.demo:
            await finish(self.demo)  # only one of them can have the headset
        folder = self.log_path.parent
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "vr-browser.log").open("wb") as log:
            # Its own profile: the sites and logins of the everyday browser stay out of this.
            self.browser = await asyncio.create_subprocess_exec(
                launcher, f"--user-data-dir={folder / 'vr-browser'}", "--no-first-run",
                "--no-default-browser-check", *arguments, env=for_games(service, self.log_path.parent),
                stdin=asyncio.subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        self.log("VR browser opened")

    async def close(self) -> None:
        tasks = list(self._views.values())
        for phone in list(self._views):
            self.drop(phone)
        # Their video processes stop before Monado does.
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.stop_monado()

    # ---------- phones ----------

    async def handle(self, phone, address: str, data: dict) -> None:
        """A message from the page's VR view. `phone` is its websocket. One phone at a time is
        the headset; the others are told so."""
        if "play" in data:
            if self.wearer not in (None, phone):
                with contextlib.suppress(ConnectionError, RuntimeError):
                    await phone.send_json({"vr": {"wait": ANOTHER_PHONE}})
            elif phone not in self._views:
                self.wearer = phone
                self.headset.center = None  # wherever it points first is straight ahead
                self._views[phone] = asyncio.create_task(self.view(phone, address))
            return
        if phone is not self.wearer:
            return
        if "q" in data:
            self.headset.turn(data["q"])
        elif "center" in data:
            self.headset.recenter()
        elif "stop" in data:
            self.drop(phone)
        elif "stats" in data:
            if time.monotonic() - self._logged > STATS_INTERVAL:
                self._logged = time.monotonic()
                self.log(f"VR on {address}: {json.dumps(data['stats'])[:400]}")
        elif phone in self._streams and ("answer" in data or "candidate" in data):
            with contextlib.suppress(ConnectionError):
                self._streams[phone].stdin.write(json.dumps(data).encode() + b"\n")

    def drop(self, phone) -> None:
        if task := self._views.pop(phone, None):
            task.cancel()
        if phone is self.wearer:
            self.wearer = None

    async def view(self, phone, address: str) -> None:
        """Sends the picture whenever there is one, through games starting and stopping."""
        async def send(message: dict) -> None:
            with contextlib.suppress(ConnectionError, RuntimeError):
                await phone.send_json({"vr": message})

        told = None
        while True:
            if not self.playing:
                if told != self.text:
                    told = self.text
                    await send({"wait": self.text})
                await asyncio.sleep(PLAYING_INTERVAL)
                continue
            told = None
            process = await asyncio.create_subprocess_exec(
                *stream_command(address, self.options), cwd=ROOT,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
            self._streams[phone] = process
            try:
                async for line in process.stdout:
                    message = json.loads(line)
                    if "at" in message:
                        stamp, *q = message["at"]
                        q = self.headset.seen_by_phone(q)
                        message = {"at": [stamp, *(round(value, 5) for value in q)]}
                    if "offer" in message:
                        message["view"] = self.degrees
                    if "error" in message:
                        self.log(f"VR video: {message['error']}")
                    await send(message)
            finally:
                self._streams.pop(phone, None)
                await finish(process)
            await asyncio.sleep(PLAYING_INTERVAL)
