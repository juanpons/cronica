"""A camera Windows shares among programs (Settings > Cameras > Allow multiple apps to use camera at the same time).
ffmpeg crashes on the pictures Windows then gives, so OpenCV reads the camera, and ffmpeg is handed its pictures."""
import re
import socket
import sys
import threading
import time

OPENS_WITHIN, GIVES_UP, RATE = 20.0, 3.0, 30


def is_shared(options):
    """Whether what `ffmpeg -list_options` writes is a shared camera: it comes in plain RGB alone, which no camera
    sends by itself, as it is too much for its cable."""
    kinds = re.findall(r"\b(pixel_format|vcodec)=(\w+)", options)
    return bool(kinds) and all(kind == ("pixel_format", "bgr24") for kind in kinds)


def pictures(index, width, height):
    """The camera's pictures as yuv420p bytes, until it gives none for GIVES_UP seconds."""
    import cv2
    camera = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    try:
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        last = time.monotonic()
        while camera.isOpened() and time.monotonic() - last < GIVES_UP:
            there, picture = camera.read()
            if not there:
                time.sleep(0.02)
                continue
            last = time.monotonic()
            if picture.shape[:2] != (height, width):
                picture = cv2.resize(picture, (width, height))
            yield cv2.cvtColor(picture, cv2.COLOR_BGR2YUV_I420).tobytes()
    finally:
        camera.release()


def feed(index, width, height):
    """ffmpeg's input for the camera, the index-th there is. It is opened when an ffmpeg asks for its pictures, and
    left when that ffmpeg ends. One ffmpeg can ask, once, from this computer."""
    width, height = width // 2 * 2, height // 2 * 2
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(OPENS_WITHIN)
    threading.Thread(target=_serve, args=(listener, index, width, height), daemon=True).start()
    return ["-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{width}x{height}", "-framerate", RATE,
            "-use_wallclock_as_timestamps", 1, "-i", f"tcp://127.0.0.1:{listener.getsockname()[1]}"]


def _serve(listener, index, width, height):
    try:
        with listener:
            asker, _ = listener.accept()
    except OSError:
        return  # Nobody asked.
    given = pictures(index, width, height)
    try:
        with asker:
            for picture in given:
                asker.sendall(picture)
    except OSError:
        pass  # Its ffmpeg has ended.
    except Exception as e:  # noqa: BLE001 - whatever OpenCV raises, ffmpeg sees the pictures end
        print(f"cronica: the shared camera ended: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
    finally:
        given.close()
