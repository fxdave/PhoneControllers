"""End to end: a fake phone over the websocket, a fake game on the real uinput device."""

import asyncio
import os
import socket
import struct
import sys

import aiohttp
import pytest
from evdev import InputDevice, ecodes

from phonecontrollers import config
from phonecontrollers.device import LOOK_MAX, LOOK_X_AXIS, LOOK_Y_AXIS
from phonecontrollers.server import Server

pytestmark = pytest.mark.skipif(not os.access("/dev/uinput", os.W_OK),
                                reason="needs write access to /dev/uinput")


# Uploads a rightward constant force at half strength, plays it, then stops and erases it.
GAME_SCRIPT = """
import sys, time
from evdev import InputDevice, ecodes, ff
game = InputDevice(sys.argv[1])
effect = ff.Effect(ecodes.FF_CONSTANT, -1, 0xC000, ff.Trigger(0, 0), ff.Replay(0, 0),
                   ff.EffectType(ff_constant_effect=ff.Constant(0x4000, ff.Envelope())))
effect_id = game.upload_effect(effect)
game.write(ecodes.EV_FF, effect_id, 1)
time.sleep(0.5)
game.write(ecodes.EV_FF, effect_id, 0)
game.erase_effect(effect_id)
print("done")
"""


def free_port() -> int:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def started_server(events):
    settings = config.sanitize({"server": {"port": free_port(), "https": False,
                                           "outgauge": False, "keepAwake": False}})
    started = asyncio.Event()

    def on_event(kind, data):
        events.append((kind, data))
        if kind == "status" and data.get("running"):
            started.set()

    server = Server(settings, on_event)
    stop = asyncio.Event()
    task = asyncio.create_task(server.run(stop, host="127.0.0.1"))
    await asyncio.wait_for(started.wait(), 5)
    return server, stop, task


async def read_until(ws, key, timeout=3.0):
    async with asyncio.timeout(timeout):
        while True:
            message = await ws.receive_json()
            if key in message:
                return message


def drain(device):
    events = []
    while (event := device.read_one()) is not None:
        events.append(event)
    return events


def test_phone_to_game_round_trip(monkeypatch):
    async def scenario():
        events = []
        server, stop, task = await started_server(events)
        url = f"http://127.0.0.1:{server.config['server']['port']}/ws"
        try:
            async with aiohttp.ClientSession() as session, session.ws_connect(url) as ws:
                first = await read_until(ws, "config")
                assert first["config"]["curves"]["post"]["c"][0] == [0, 0]
                await ws.send_json({"hello": {"id": "abc", "controls": ["b", "t"]}})
                await ws.send_json({"t": 0.5, "b": 0, "c": 0.5, "r": {"t": 0.5}})
                await asyncio.sleep(0.2)
                assert server.wheel.output("t") == pytest.approx(0.5, abs=0.002)
                # The clutch output curve is applied on the PC.
                assert server.wheel.output("c") == pytest.approx(1 - 0.5**4, abs=0.01)

                # A game opening the device gets every axis resent, the untouched brake too.
                game = InputDevice(server.status["device"])
                try:
                    await asyncio.sleep(0.6)
                    seen = drain(game)
                    brake = [e.value for e in seen if e.type == ecodes.EV_ABS
                             and e.code == ecodes.ABS_Z]
                    assert brake[-2:] == [1, 0]

                    # Force feedback: a constant force a game plays reaches the phone. The game
                    # runs as its own process: an upload blocks until the server answers, and
                    # python-evdev holds the interpreter lock while it waits.
                    player = await asyncio.create_subprocess_exec(
                        sys.executable, "-c", GAME_SCRIPT, server.status["device"],
                        stdout=asyncio.subprocess.PIPE)
                    message = await read_until(ws, "ff", timeout=10)
                    while message["ff"]["force"] == 0:
                        message = await read_until(ws, "ff", timeout=10)
                    assert message["ff"]["force"] == pytest.approx(0.5, abs=0.01)
                    output, _ = await asyncio.wait_for(player.communicate(), 10)
                    assert player.returncode == 0 and output.strip() == b"done"
                finally:
                    game.close()

                # The hub's quick switch: handed to whoever owns the settings.
                await ws.send_json({"set": {"path": ["wheel", "steerMode"], "value": "gyro"}})
                await ws.send_json({"set": {"path": ["server", "port"], "value": 1}})
                await asyncio.sleep(0.2)
                sets = [data for kind, data in events if kind == "set"]
                assert sets == [{"path": ("wheel", "steerMode"), "value": "gyro"}]

                phones = [data for kind, data in events if kind == "phones"][-1]
                assert phones[0]["id"] == "abc"
                assert phones[0]["controls"] == ["b", "t"]

                # The desktop app picks what a phone shows.
                await ws.send_json({"hello": {"id": "abc", "controls": ["b", "t"],
                                              "buttons": [2, 3, "x", 99]}})
                await asyncio.sleep(0.1)
                phones = [data for kind, data in events if kind == "phones"][-1]
                assert phones[0]["buttons"] == [2, 3]
                server.show_on_phone(phones[0]["key"], "button-4", True)
                assert (await read_until(ws, "show"))["show"] == {"widget": "button-4",
                                                                  "shown": True}

                # Looking around: the steering phone turned right turns the camera right
                # until it gets there, and recentering presses the camera reset.
                server.config["look"]["enabled"] = True
                await ws.send_json({"l": 20.0})
                await asyncio.sleep(0.1)
                assert server.wheel.look > 0
                await asyncio.sleep(1.5)
                assert server.look.angle == pytest.approx(45.0, abs=1.0)
                assert server.wheel.look == 0
                await ws.send_json({"lookCenter": True})
                await asyncio.sleep(0.05)
                assert server.wheel.buttons & (1 << 14)
                assert server.look.angle == 0
                await asyncio.sleep(0.3)
                assert not server.wheel.buttons & (1 << 14)

                # With the BeamNG.drive mod the angle goes out directly, past the axis's
                # limit, and the axis stays still.
                angles = []
                listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                listener.bind(("127.0.0.1", 0))
                listener.setblocking(False)
                asyncio.get_running_loop().add_reader(
                    listener, lambda: angles.append(float(listener.recv(64).split()[0])))
                monkeypatch.setattr("phonecontrollers.server.BEAMNG_LOOK_ADDRESS",
                                    listener.getsockname())
                server.config["look"].update(output="beamng", gain=6.0, deadzone=0)
                await ws.send_json({"l": -45.0})
                await asyncio.sleep(0.05)
                assert angles[-1] == pytest.approx(-270.0)
                assert server.wheel.look == 0
                await asyncio.sleep(0.3)
                assert angles.count(angles[-1]) >= 2       # repeated while it holds still

                # Nodding only counts with its switch on.
                server.config["look"].update(nod=True, nodGain=2.0)
                await ws.send_json({"l": -45.0, "n": 10.0})
                await asyncio.sleep(0.05)
                assert server.nod_angle == pytest.approx(20.0)
                server.config["look"]["nod"] = False
                await ws.send_json({"l": -45.0, "n": 10.0})
                await asyncio.sleep(0.05)
                assert server.nod_angle == 0.0

                # The app's button recenters every phone, and the mod hears it; no camera
                # reset button is pressed as the mod owns the view.
                server.center_look_from_pc()
                reply = await ws.receive_json()
                while "lookCenter" not in reply:
                    reply = await ws.receive_json()
                assert angles[-1] == 0.0
                assert not server.wheel.own_buttons & (1 << 14)

                # Back on the axis: the view is let go.
                await ws.send_json({"l": 10.0})
                await asyncio.sleep(0.05)
                assert angles[-1] == pytest.approx(60.0)
                server.config["look"]["output"] = "axis"
                await asyncio.sleep(0.05)
                assert angles[-1] == 0.0

                # OpenTrack's message: the place right, up and back, the turns left and up.
                heads = []
                tracker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                tracker.bind(("127.0.0.1", 0))
                tracker.setblocking(False)
                asyncio.get_running_loop().add_reader(
                    tracker, lambda: heads.append(struct.unpack("<6d", tracker.recv(64))))
                monkeypatch.setattr("phonecontrollers.server.OPENTRACK_ADDRESS",
                                    tracker.getsockname())
                server.config["look"].update(output="opentrack", gain=3.0, nod=True,
                                             nodGain=1.0, headMove=True, lean=0)
                heard = len(angles)
                await ws.send_json({"l": 30.0, "n": 10.0})
                await asyncio.sleep(0.4)
                right, up, back, left, tilt, roll = heads[-1]
                assert (left, tilt, roll) == pytest.approx((-90.0, 10.0, 0.0))
                assert right > 0.05 and back > 0.05
                assert len(angles) == heard and server.wheel.look == 0
                # The game only counts a message whose first number changed.
                assert all(a[0] != b[0] for a, b in zip(heads, heads[1:]))
                # From one to the other: the first lets go of the view.
                server.config["look"]["output"] = "beamng"
                await asyncio.sleep(0.05)
                assert heads[-1][3:] == (0.0, 0.0, 0.0)
                assert angles[-1] == pytest.approx(90.0)
                server.config["look"]["output"] = "axis"
                await asyncio.sleep(0.05)
                assert angles[-1] == 0.0
                asyncio.get_running_loop().remove_reader(tracker)
                tracker.close()

                # The X/Y axes hold the direction itself, nod included, for the game to bind;
                # the speed axis stays still.
                server.config["look"].update(output="position", gain=3.0, nod=True,
                                             nodGain=1.0)
                await ws.send_json({"l": 30.0, "n": -17.0})
                await asyncio.sleep(0.1)
                assert server.wheel.look_position[LOOK_X_AXIS] == round(LOOK_MAX / 2)
                assert server.wheel.look_position[LOOK_Y_AXIS] == round(-LOOK_MAX / 5)
                assert server.wheel.look == 0
                assert angles[-1] == 0.0
                server.config["look"]["output"] = "axis"
                await asyncio.sleep(0.05)
                assert server.wheel.look_position == {LOOK_X_AXIS: 0, LOOK_Y_AXIS: 0}
                assert server.nod_angle == 0.0
                asyncio.get_running_loop().remove_reader(listener)
                listener.close()
            await asyncio.sleep(0.2)
            # The phone left: nothing stays pressed.
            assert server.wheel.output("t") == 0
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)

    asyncio.run(scenario())
