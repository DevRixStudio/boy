
# ============================================================
# BOY AUDIO ENGINE
# Version: 1.0.0
# Python: 3.10+
# Single-file audio engine
# No aiortc / No av / No external Python dependencies
# ============================================================

import os
import io
import wave
import time
import math
import array
import struct
import threading
import urllib.request
import urllib.parse
from pathlib import Path


__version__ = "1.0.0"


# ============================================================
# EXCEPTIONS
# ============================================================

class BOYError(Exception):
    pass


class AudioFormatError(BOYError):
    pass


class PlaybackError(BOYError):
    pass


# ============================================================
# AUDIO DECODER
# ============================================================

class Decoder:

    @staticmethod
    def load_wav(filename):

        try:
            with wave.open(filename, "rb") as wav:

                if wav.getcomptype() != "NONE":
                    raise AudioFormatError(
                        "Only uncompressed PCM WAV is supported."
                    )

                channels = wav.getnchannels()
                rate = wav.getframerate()
                width = wav.getsampwidth()
                frames = wav.readframes(wav.getnframes())

                return {
                    "data": frames,
                    "channels": channels,
                    "rate": rate,
                    "width": width,
                    "duration": wav.getnframes() / rate
                }

        except wave.Error as error:
            raise AudioFormatError(str(error))


# ============================================================
# AUDIO PROCESSOR
# ============================================================

class Processor:

    @staticmethod
    def volume(data, width, percent):

        percent = max(0, min(100, int(percent)))

        if percent == 100:
            return data

        if percent == 0:
            return bytes(len(data))

        factor = percent / 100.0

        if width == 1:

            return bytes(
                max(0, min(255, int((x - 128) * factor + 128)))
                for x in data
            )

        if width == 2:

            samples = array.array("h")
            samples.frombytes(data)

            for i in range(len(samples)):
                samples[i] = max(
                    -32768,
                    min(32767, int(samples[i] * factor))
                )

            return samples.tobytes()

        if width == 4:

            samples = array.array("i")
            samples.frombytes(data)

            for i in range(len(samples)):
                samples[i] = max(
                    -2147483648,
                    min(2147483647, int(samples[i] * factor))
                )

            return samples.tobytes()

        raise AudioFormatError("Unsupported sample width.")

    @staticmethod
    def silence(data):
        return bytes(len(data))


# ============================================================
# DOWNLOADER
# ============================================================

class Downloader:

    @staticmethod
    def download(url, destination=None, max_size=50 * 1024 * 1024):

        parsed = urllib.parse.urlparse(url)

        if parsed.scheme not in ("http", "https"):
            raise BOYError("Invalid audio URL.")

        if destination is None:

            filename = os.path.basename(parsed.path)

            if not filename:
                filename = "boy_audio.bin"

            destination = os.path.join(
                os.getcwd(),
                filename
            )

        temporary = destination + ".part"

        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "BOY-Audio-Engine/1.0"
            }
        )

        total = 0

        try:

            with urllib.request.urlopen(
                request,
                timeout=30
            ) as response:

                with open(temporary, "wb") as file:

                    while True:

                        block = response.read(65536)

                        if not block:
                            break

                        total += len(block)

                        if total > max_size:
                            raise BOYError(
                                "Audio file exceeds maximum size."
                            )

                        file.write(block)

            if total == 0:
                raise BOYError("Empty download.")

            os.replace(temporary, destination)

            return destination

        except Exception:

            if os.path.exists(temporary):
                os.remove(temporary)

            raise


# ============================================================
# PLAYER
# ============================================================

class Player:

    def __init__(self, chunk_ms=20):

        self.chunk_ms = chunk_ms

        self.volume = 100

        self._stop = threading.Event()
        self._pause = threading.Event()

        self._thread = None
        self._lock = threading.RLock()

        self._state = "idle"

        self._source = None
        self._metadata = None
        self._error = None

    @property
    def state(self):
        return self._state

    @property
    def source(self):
        return self._source

    @property
    def metadata(self):
        return self._metadata

    @property
    def error(self):
        return self._error

    def set_volume(self, value):

        value = int(value)

        if value < 0 or value > 100:
            raise ValueError("Volume must be between 0 and 100.")

        self.volume = value

        return self

    def play(self, filename, sink, on_finish=None, on_error=None):

        self.stop()

        if not os.path.isfile(filename):
            raise FileNotFoundError(filename)

        if not callable(sink):
            raise TypeError("sink must be callable")

        metadata = Decoder.load_wav(filename)

        self._source = filename
        self._metadata = metadata
        self._error = None

        self._stop.clear()
        self._pause.clear()

        def worker():

            try:

                with wave.open(filename, "rb") as wav:

                    rate = wav.getframerate()
                    channels = wav.getnchannels()
                    width = wav.getsampwidth()

                    frames = max(
                        1,
                        int(rate * self.chunk_ms / 1000)
                    )

                    self._state = "playing"

                    while not self._stop.is_set():

                        if self._pause.is_set():

                            self._state = "paused"

                            time.sleep(0.02)

                            continue

                        self._state = "playing"

                        pcm = wav.readframes(frames)

                        if not pcm:
                            break

                        pcm = Processor.volume(
                            pcm,
                            width,
                            self.volume
                        )

                        sink(
                            pcm,
                            rate,
                            channels,
                            width
                        )

                self._state = (
                    "stopped"
                    if self._stop.is_set()
                    else "finished"
                )

                if not self._stop.is_set() and on_finish:
                    on_finish()

            except Exception as error:

                self._error = error
                self._state = "error"

                if on_error:
                    on_error(error)

        self._thread = threading.Thread(
            target=worker,
            daemon=True,
            name="BOY-Player"
        )

        self._thread.start()

        return self

    def pause(self):

        if self._state != "playing":
            raise PlaybackError("Nothing is playing.")

        self._pause.set()

        return self

    def resume(self):

        if self._state != "paused":
            raise PlaybackError("Playback is not paused.")

        self._pause.clear()

        return self

    def stop(self):

        self._stop.set()
        self._pause.clear()

        if self._thread:

            if self._thread.is_alive():

                if self._thread is not threading.current_thread():
                    self._thread.join(timeout=2)

        if self._state not in ("idle", "finished", "error"):
            self._state = "stopped"

        return self

    def wait(self, timeout=None):

        if self._thread:
            self._thread.join(timeout)

        return self._state


# ============================================================
# MAIN BOY ENGINE
# ============================================================

class BOY:

    def __init__(self, chunk_ms=20):

        self.player = Player(chunk_ms)

        self._players = {}

    def download(self, url, destination=None):

        return Downloader.download(
            url,
            destination
        )

    def play(self, source, sink, group="default",
             on_finish=None, on_error=None):

        player = self._players.get(group)

        if player:
            player.stop()

        player = Player()

        self._players[group] = player

        player.set_volume(self.player.volume)

        player.play(
            source,
            sink,
            on_finish,
            on_error
        )

        return player

    def pause(self, group="default"):

        player = self._players.get(group)

        if not player:
            raise PlaybackError("No active player.")

        return player.pause()

    def resume(self, group="default"):

        player = self._players.get(group)

        if not player:
            raise PlaybackError("No active player.")

        return player.resume()

    def stop(self, group="default"):

        player = self._players.get(group)

        if player:
            player.stop()

        return self

    def stop_all(self):

        for player in self._players.values():
            player.stop()

        return self

    def set_volume(self, value, group=None):

        if group is None:

            self.player.set_volume(value)

            for player in self._players.values():
                player.set_volume(value)

        else:

            player = self._players.get(group)

            if player:
                player.set_volume(value)

        return self

    def status(self, group="default"):

        player = self._players.get(group)

        if not player:
            return {
                "state": "idle",
                "source": None
            }

        return {
            "state": player.state,
            "source": player.source,
            "error": str(player.error) if player.error else None
        }

    def close(self):

        self.stop_all()


# ============================================================
# PUBLIC API
# ============================================================

__all__ = [
    "BOY",
    "Player",
    "Decoder",
    "Processor",
    "Downloader",
    "BOYError",
    "AudioFormatError",
    "PlaybackError",
    "__version__"
]
