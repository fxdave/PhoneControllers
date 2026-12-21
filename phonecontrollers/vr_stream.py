"""Sends Monado's pictures to one phone over WebRTC. Runs as its own process, started by vr.py,
so nothing that goes wrong in the video can take the wheel along. Ends when the pictures stop.

Signalling goes over stdin and stdout, one JSON object per line."""

import contextlib
import json
import mmap
import sys
import threading
import time
from collections import deque

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstSdp", "1.0")
gi.require_version("GstWebRTC", "1.0")
from gi.repository import GLib, Gst, GstSdp, GstWebRTC  # noqa: E402

from .vr import PICTURE, PICTURES, PICTURES_MAGIC, PICTURES_OFFSET, reachable  # noqa: E402

# No new picture for this long, in seconds: the game has closed.
IDLE = 2.0


class Pictures:
    """The shared file Monado writes its pictures to."""

    def __init__(self, path: str) -> None:
        with open(path, "rb") as file:
            self.map = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)
        magic, self.width, self.height, _, self.slots, self.size, _ = self.header()
        if magic != PICTURES_MAGIC:
            raise ValueError("not Monado's pictures")

    def header(self) -> tuple:
        return PICTURES.unpack_from(self.map)

    def after(self, number: int) -> tuple[int, bytes, tuple] | None:
        """The newest picture, and where the head was, once there is one newer than `number`."""
        deadline = time.monotonic() + IDLE
        while (count := self.header()[6]) == number:
            if time.monotonic() > deadline:
                return None
            time.sleep(0.001)
        slot = (count - 1) % self.slots
        head = PICTURE.unpack_from(self.map, PICTURES.size + slot * PICTURE.size)[2:6]
        start = PICTURES_OFFSET + slot * self.size
        # Copied well before Monado comes back around to this slot.
        return count, self.map[start:start + self.size], head


def sent_size(width: int, height: int, wanted: int) -> tuple[int, int]:
    """The size to send for pictures at most `wanted` high: same shape, even numbers."""
    wanted = min(wanted, height)
    return round(width * wanted / height / 2) * 2, wanted // 2 * 2


def pipeline_text(source: str, fps: int, kbps: int, size: tuple[int, int]) -> str:
    scaled = f"width={size[0]},height={size[1]}"
    if Gst.ElementFactory.find("vah264enc"):
        encode = ("vapostproc ! video/x-raw(memory:VAMemory),format=NV12,"
                  f"{scaled} ! vah264enc name=encoder "
                  f"rate-control=cbr bitrate={kbps} key-int-max={fps * 2} b-frames=0 "
                  "ref-frames=1 target-usage=6")
    else:
        encode = (f"videoconvertscale ! video/x-raw,{scaled} ! x264enc name=encoder tune=zerolatency speed-preset=ultrafast "
                  f"bitrate={kbps} key-int-max={fps * 2}")
    return (f"{source} ! video/x-raw,framerate={fps}/1 ! "
            "queue leaky=downstream max-size-buffers=1 max-size-bytes=0 max-size-time=0 ! "
            f"{encode} ! video/x-h264,profile=constrained-baseline ! h264parse ! "
            "rtph264pay name=pay config-interval=-1 aggregate-mode=zero-latency ! "
            "application/x-rtp,media=video,encoding-name=H264,payload=96 ! "
            "webrtcbin name=rtc bundle-policy=max-bundle latency=0")


def main() -> int:
    path, address, fps, kbps = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    wanted = int(sys.argv[5])
    pictures = Pictures(path)
    Gst.init(None)
    loop = GLib.MainLoop()
    writing = threading.Lock()

    def say(message: dict) -> None:
        with writing:
            print(json.dumps(message), flush=True)

    pipeline = Gst.parse_launch(pipeline_text(
        "appsrc name=pictures is-live=true format=time max-buffers=1 "
        f"leaky-type=downstream caps=video/x-raw,format=RGBA,width={pictures.width},"
        f"height={pictures.height},framerate={fps}/1", fps, kbps,
        sent_size(pictures.width, pictures.height, wanted)))
    rtc = pipeline.get_by_name("rtc")
    source = pipeline.get_by_name("pictures")
    heads = deque(maxlen=60)  # (time, orientation) of the pictures being compressed
    encoder = pipeline.get_by_name("encoder")
    first: dict[str, int] = {}  # time of the first picture into and out of the encoder

    def passing(side: str):
        """Encoders move all times by the same amount, which the first picture shows."""
        def probe(_pad, info):
            first[side] = info.get_buffer().pts
            return Gst.PadProbeReturn.REMOVE
        encoder.get_static_pad(side).add_probe(Gst.PadProbeType.BUFFER, probe)

    passing("sink")
    passing("src")

    def sending(_pad, info):
        """Tells the phone where the head was for the picture about to be sent. The browser
        knows each picture by the time in its packets."""
        several = info.type & Gst.PadProbeType.BUFFER_LIST
        packet = info.get_buffer_list().get(0) if several else info.get_buffer()
        time_in = packet.pts - first["src"] + first["sink"]
        while heads and heads[0][0] <= time_in:
            at, head = heads.popleft()
            if at == time_in:
                stamp = int.from_bytes(packet.extract_dup(4, 4), "big")
                say({"at": [stamp, *(round(value, 5) for value in head)]})
        return Gst.PadProbeReturn.OK

    pipeline.get_by_name("pay").get_static_pad("src").add_probe(
        Gst.PadProbeType.BUFFER | Gst.PadProbeType.BUFFER_LIST, sending)

    def offer(_) -> None:
        def created(promise, *_):
            reply = promise.get_reply()  # kept: the description lives inside it
            description = reply.get_value("offer")
            rtc.emit("set-local-description", description, Gst.Promise.new())
            say({"offer": description.sdp.as_text()})

        rtc.emit("create-offer", None, Gst.Promise.new_with_change_func(created))

    def receive(data: dict) -> bool:
        try:
            negotiate(data)
        except (KeyError, TypeError, ValueError) as error:
            say({"error": f"bad message from the phone: {error!r}"})
        return False

    def negotiate(data: dict) -> None:
        if data.get("answer"):
            _, sdp = GstSdp.SDPMessage.new_from_text(reachable(data["answer"], address))
            answer = GstWebRTC.WebRTCSessionDescription.new(GstWebRTC.WebRTCSDPType.ANSWER, sdp)
            rtc.emit("set-remote-description", answer, Gst.Promise.new())
        elif data.get("candidate"):
            rtc.emit("add-ice-candidate", data["candidate"]["sdpMLineIndex"],
                     reachable(data["candidate"]["candidate"], address))

    def read() -> None:
        for line in sys.stdin:
            with contextlib.suppress(ValueError):
                GLib.idle_add(receive, json.loads(line))
        GLib.idle_add(loop.quit)

    def feed() -> None:
        number, due = pictures.header()[6], 0.0
        while picture := pictures.after(number):
            number, pixels, head = picture
            # Monado draws 60 a second; leave some out when fewer are wanted.
            now = time.monotonic()
            if now < due - 0.004:
                continue
            due = max(due + 1 / fps, now)
            at = source.get_current_running_time()
            if at == Gst.CLOCK_TIME_NONE:
                continue  # still starting
            picture = Gst.Buffer.new_wrapped(pixels)
            picture.pts = at
            heads.append((at, head))
            source.emit("push-buffer", picture)
        GLib.idle_add(loop.quit)

    def failed(_bus, message) -> None:
        say({"error": message.parse_error()[0].message})
        loop.quit()

    rtc.connect("on-negotiation-needed", offer)
    rtc.connect("on-ice-candidate", lambda _, line, text: say(
        {"candidate": {"sdpMLineIndex": line, "candidate": text}}))
    bus = pipeline.get_bus()
    bus.add_signal_watch()
    bus.connect("message::error", failed)
    threading.Thread(target=read, daemon=True).start()
    pipeline.set_state(Gst.State.PLAYING)
    threading.Thread(target=feed, daemon=True).start()
    loop.run()
    pipeline.set_state(Gst.State.NULL)
    return 0


if __name__ == "__main__":
    sys.exit(main())
