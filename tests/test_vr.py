"""The phone's orientation on its way to Monado."""

import asyncio
import os
import socket
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from phonecontrollers import config, vr
SCRIPT = (Path(__file__).parent.parent / "static" / "vr.js").read_text()


def rotate(q, v):
    x, y, z, w = vr.multiply(vr.multiply(q, (*v, 0.0)), (-q[0], -q[1], -q[2], q[3]))
    return x, y, z


def phone(alpha, beta, gamma, angle):
    functions = re.search(r"  function multiply.*?\n  }\n.*?  function orientation.*?\n  }\n",
                          SCRIPT, re.S)[0]
    code = f"{functions}console.log(JSON.stringify(orientation({alpha},{beta},{gamma},{angle})))"
    return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True,
                                     check=True).stdout)


def test_packet_layout():
    packet = vr.head_packet((0.1, 0.2, 0.3, 0.9))
    assert len(packet) == vr.PACKET_SIZE == 376
    assert packet[:8] == b"mndrmt3\0"
    assert vr.struct.unpack_from("<4f", packet, 104) == pytest.approx((0.1, 0.2, 0.3, 0.9))


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize("alpha, forward", [(0, None), (40, None)])
def test_phone_upright_in_landscape_is_level(alpha, forward):
    # Landscape, turned counterclockwise (angle 90), screen facing the wearer: gamma is -90.
    q = phone(alpha, 0, -90, 90)
    level = vr.multiply(vr.undo_heading(q), q)
    assert rotate(level, (0, 0, -1)) == pytest.approx((0, 0, -1), abs=1e-6)
    assert rotate(level, (0, 1, 0)) == pytest.approx((0, 1, 0), abs=1e-6)


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_turning_left_turns_the_head_left():
    start = phone(0, 0, -90, 90)
    turned = vr.multiply(vr.undo_heading(start), phone(30, 0, -90, 90))
    # alpha grows counterclockwise seen from above, so this is to the left: -x.
    assert rotate(turned, (0, 0, -1)) == pytest.approx(
        (-math.sin(math.radians(30)), 0, -math.cos(math.radians(30))), abs=1e-6)


def test_bad_orientation_is_refused():
    with pytest.raises(ValueError):
        vr.normalized([0, 0, 0, 0])
    with pytest.raises(ValueError):
        vr.normalized([float("nan"), 0, 0, 1])


def test_hidden_phone_address_is_replaced():
    line = "candidate:1 1 udp 2113937151 0f9c4c5e-1c1a-4a57-9d3e-0c8f0f6a1b2c.local 5000 typ host"
    assert "192.0.2.7 5000" in vr.reachable(line, "192.0.2.7")


class FakePhone:
    def __init__(self):
        self.sent = asyncio.Queue()

    async def send_json(self, message):
        await self.sent.put(message["vr"])


def test_video_survives_games_coming_and_going(monkeypatch, tmp_path):
    """Waits without a game, plays with one, and starts over when the streamer dies."""
    async def scenario():
        monkeypatch.setattr(vr, "PLAYING_INTERVAL", 0.01)
        games = iter("78")
        # Offers, repeats what it's told once, then dies like one whose game closed.
        script = ("import sys, json; print(json.dumps({'offer': sys.argv[1]}), flush=True); "
                  "print(sys.stdin.readline().strip(), flush=True); sys.exit(1)")
        monkeypatch.setattr(vr, "stream_command",
                            lambda *_: [sys.executable, "-c", script, next(games)])
        headset = vr.Vr(lambda _: None, lambda _: None, tmp_path / "log")
        headset.running, headset.text = True, "Ready"
        phone = FakePhone()

        async def heard():
            return await asyncio.wait_for(phone.sent.get(), 10)

        await headset.handle(phone, "192.0.2.7", {"play": True})
        assert await heard() == {"wait": "Ready"}
        headset.playing = True
        assert await heard() == {"offer": "7", "view": 110}
        await headset.handle(phone, "192.0.2.7", {"answer": "yes"})
        assert await heard() == {"answer": "yes"}
        assert await heard() == {"offer": "8", "view": 110}
        task = headset._views[phone]
        headset.drop(phone)
        await asyncio.gather(task, return_exceptions=True)
        assert not headset._views and not headset._streams

    asyncio.run(scenario())


def test_phone_may_turn_it_on():
    assert config.phone_change({"path": ["vr", "enabled"], "value": True})
    assert not config.phone_change({"path": ["vr", "mbps"], "value": 150})
    assert config.sanitize({"vr": {"mbps": 9999}})["vr"]["mbps"] == 150
    assert config.phone_change({"path": ["vr", "eyes"], "value": 38}) == (("vr", "eyes"), 38)
    assert not config.phone_change({"path": ["vr", "eyes"], "value": 99})
    assert config.phone_change({"path": ["vr", "bend"], "value": 0}) == (("vr", "bend"), 0)
    assert not config.phone_change({"path": ["vr", "zoom"], "value": 10})
    assert not config.phone_change({"path": ["vr", "eyes"], "value": "38"})


def test_pictures_come_out_newest_first(tmp_path):
    vr_stream = pytest.importorskip("phonecontrollers.vr_stream")
    path = tmp_path / "pictures"
    assert vr.pictures_drawn(path) == 0
    size = 2 * 1 * 4
    header = vr.PICTURES.pack(vr.PICTURES_MAGIC, 2, 1, 8, 4, size, 6)
    slots = b"".join(bytes([slot]) * size for slot in range(4))
    heads = vr.PICTURE.pack(5, 0, *[0.0] * 7) + vr.PICTURE.pack(6, 0, 0.0, 0.0, 0.6, 0.8, *[0.0] * 3)
    path.write_bytes((header + heads).ljust(vr.PICTURES_OFFSET, b"\0") + slots)
    assert vr.pictures_drawn(path) == 6
    pictures = vr_stream.Pictures(str(path))
    # The sixth picture is in the second of four slots.
    assert pictures.after(5) == (6, bytes([1]) * size, pytest.approx((0.0, 0.0, 0.6, 0.8)))


def test_pictures_are_made_smaller_but_never_larger():
    vr_stream = pytest.importorskip("phonecontrollers.vr_stream")
    assert vr_stream.sent_size(1920, 1080, 720) == (1280, 720)
    assert vr_stream.sent_size(1920, 1080, 540) == (960, 540)
    assert vr_stream.sent_size(1280, 720, 1080) == (1280, 720)


def test_new_video_settings_restart_the_video(tmp_path):
    class Process:
        stopped = 0

        def terminate(self):
            self.stopped += 1

    async def scenario():
        headset, process = vr.Vr(lambda _: None, lambda _: None, tmp_path / "log"), Process()
        headset._streams["phone"] = process
        await headset.apply(dict(headset.options, eyes=40))
        assert process.stopped == 0
        await headset.apply(dict(headset.options, size=540))
        assert process.stopped == 1

    asyncio.run(scenario())


def test_phone_gets_back_the_orientation_it_sent():
    headset = vr.Headset()
    headset.turn(phone(70, 80, 5, 90))
    headset.turn(phone(40, 95, -20, 90))
    used = vr.multiply(headset.center, headset.last)
    assert headset.seen_by_phone(used) == pytest.approx(headset.last)


def test_browser_waits_for_the_headset(monkeypatch, tmp_path):
    """Opens once the headset is on, pointed at Monado and with its own profile."""
    for name in ("monado-service", vr.BROWSER):
        program = tmp_path / "bin" / name
        program.parent.mkdir(exist_ok=True)
        program.write_text('#!/bin/sh\necho "$XR_RUNTIME_JSON $*"\n')
        program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/run/current-system/sw/bin:/usr/bin:/bin")

    async def scenario():
        headset = vr.Vr(lambda _: None, lambda _: None, tmp_path / "data" / "log")
        opening = asyncio.create_task(headset.open_browser("https://example.com"))
        await asyncio.sleep(0.3)
        assert headset.browser is None
        headset.running = True
        await opening
        await headset.browser.wait()
        said = (tmp_path / "data" / "vr-browser.log").read_text()
        assert said.startswith(str(tmp_path / "share/openxr/1/openxr_monado.json"))
        assert f"--user-data-dir={tmp_path / 'data' / 'vr-browser'}" in said
        assert said.rstrip().endswith("https://example.com")

    asyncio.run(scenario())


def test_games_use_the_phone_only_while_the_headset_is_on(tmp_path):
    launcher = tmp_path / "data" / "vr-game"
    vr.write_game_launcher(launcher, str(tmp_path / "bin" / "monado-service"))

    def start():
        script = 'echo "$XR_RUNTIME_JSON,$PRESSURE_VESSEL_IMPORT_OPENXR_1_RUNTIMES,$1"'
        env = {key: value for key, value in os.environ.items() if key != "XR_RUNTIME_JSON"}
        return subprocess.run([launcher, "sh", "-c", script, "game", "two words"], text=True,
                              env=dict(env, XDG_RUNTIME_DIR=str(tmp_path)),
                              capture_output=True, check=True).stdout.strip()

    assert start() == ",,two words"
    with socket.socket(socket.AF_UNIX) as monado:
        monado.bind(str(tmp_path / "monado_comp_ipc"))
        assert start() == f"{tmp_path / 'share/openxr/1/openxr_monado.json'},1,two words"


def fake_monado(tmp_path, markers: bool) -> None:
    """A monado-service that starts like the real one and runs until its input closes."""
    program = tmp_path / "bin" / "monado-service"
    program.parent.mkdir(exist_ok=True)
    held = " ".join(marker.decode() for marker in vr.MONADO_MARKERS) if markers else ""
    program.write_text(f'#!/bin/sh\n# {held}\necho "service has started"\ncat > /dev/null\n')
    program.chmod(0o755)


@pytest.mark.parametrize("markers", [True, False])
def test_monado_is_started_only_with_the_patches(monkeypatch, tmp_path, markers):
    fake_monado(tmp_path, markers)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/run/current-system/sw/bin:/usr/bin:/bin")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    if not markers:
        # The header is in the real program anyway; a missing patch alone is enough.
        monkeypatch.setitem(vr.MONADO_MARKERS, b"not in the fake", "the stream patch")
    said = []

    async def scenario():
        headset = vr.Vr(lambda _: None, said.append, tmp_path / "data" / "log")
        await headset.apply(dict(headset.options, enabled=True))
        for _ in range(200):
            if headset.running or (said and "needs" in said[-1]):
                break
            await asyncio.sleep(0.01)
        await headset.close()
        return headset

    headset = asyncio.run(scenario())
    if markers:
        assert vr.READY in said and said[-1] == "Off"
        assert (tmp_path / "data" / vr.GAME_LAUNCHER).exists()
    else:
        assert any("needs" in text and "the stream patch" in text for text in said)
        assert not headset.running


def test_monado_markers_are_in_the_patches():
    root = Path(__file__).parent.parent / "patches"
    for marker, what in vr.MONADO_MARKERS.items():
        if what.startswith("patches/"):
            assert marker.decode() in (root.parent / what).read_text()
    stream = (root / "monado-stream-file.patch").read_text()
    assert f"{vr.PICTURES_MAGIC:#x}ull" in stream
    # struct stream_header without its slots, and struct stream_slot.
    assert (vr.PICTURES.size, vr.PICTURE.size) == (40, 48)
    assert f"#define STREAM_HEADER_SIZE {vr.PICTURES_OFFSET}" in stream


def test_one_phone_at_a_time_is_the_headset(monkeypatch, tmp_path):
    async def scenario():
        monkeypatch.setattr(vr, "PLAYING_INTERVAL", 0.01)
        headset = vr.Vr(lambda _: None, lambda _: None, tmp_path / "log")
        headset.text = "Ready"
        first, second = FakePhone(), FakePhone()
        await headset.handle(first, "192.0.2.7", {"play": True})
        await headset.handle(second, "192.0.2.8", {"play": True})
        assert await asyncio.wait_for(second.sent.get(), 5) == {"wait": vr.ANOTHER_PHONE}
        await headset.handle(second, "192.0.2.8", {"q": [0, 0.7071, 0, 0.7071]})
        assert headset.headset.last == (0.0, 0.0, 0.0, 1.0)  # not the second phone's
        headset.drop(first)
        await headset.handle(second, "192.0.2.8", {"play": True})
        assert headset.wearer is second
        await headset.close()

    asyncio.run(scenario())


def test_launch_option_works_without_monado(tmp_path):
    launcher = tmp_path / "vr-game"
    vr.write_game_launcher(launcher, None)
    out = subprocess.run([launcher, "echo", "game"], capture_output=True, text=True, check=True)
    assert out.stdout == "game\n"


def test_bundled_runtime_is_copied_where_games_find_it(monkeypatch, tmp_path):
    """The AppImage's runtime library goes to a lasting place, which the launcher names."""
    bundled = tmp_path / "appimage" / "libopenxr_monado.so"
    bundled.parent.mkdir()
    bundled.write_bytes(b"one")
    monkeypatch.setattr(vr, "BUNDLED_RUNTIME", bundled)
    folder = tmp_path / "data"
    manifest = vr.runtime_manifest("/somewhere/bin/monado-service", folder)
    library = json.loads(manifest.read_text())["runtime"]["library_path"]
    assert library == str(folder / "openxr" / "libopenxr_monado.so")
    assert Path(library).read_bytes() == b"one"
    bundled.write_bytes(b"two")  # a newer AppImage
    vr.runtime_manifest("/somewhere/bin/monado-service", folder)
    assert Path(library).read_bytes() == b"two"
    vr.write_game_launcher(folder / vr.GAME_LAUNCHER, "/somewhere/bin/monado-service")
    assert str(manifest) in (folder / vr.GAME_LAUNCHER).read_text()


def test_the_appimages_stand_in_is_seen_through(tmp_path):
    """sharun's bin/monado-service starts shared/bin/monado-service, which has the patches."""
    (tmp_path / "bin").mkdir()
    (tmp_path / "shared" / "bin").mkdir(parents=True)
    (tmp_path / "bin" / "monado-service").write_bytes(b"sharun")
    (tmp_path / "shared" / "bin" / "monado-service").write_bytes(b" ".join(vr.MONADO_MARKERS))
    assert vr.missing_from(str(tmp_path / "bin" / "monado-service")) == []
