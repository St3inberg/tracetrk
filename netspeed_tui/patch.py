"""Hook into speedtest-cli's transfer threads so we can sample bytes
transferred in real time, instead of only getting a final average."""
import threading
import timeit

import speedtest

_lock = threading.Lock()
_counter = {"bytes": 0}


def reset():
    with _lock:
        _counter["bytes"] = 0


def total_bytes():
    with _lock:
        return _counter["bytes"]


class LiveDownloader(speedtest.HTTPDownloader):
    def run(self):
        try:
            if (timeit.default_timer() - self.starttime) <= self.timeout:
                f = self._opener(self.request)
                while (not self._shutdown_event.isSet() and
                       (timeit.default_timer() - self.starttime) <= self.timeout):
                    chunk = len(f.read(10240))
                    self.result.append(chunk)
                    if chunk == 0:
                        break
                    with _lock:
                        _counter["bytes"] += chunk
                f.close()
        except IOError:
            pass
        except speedtest.HTTP_ERRORS:
            pass


class LiveUploaderData(speedtest.HTTPUploaderData):
    def read(self, n=10240):
        chunk = super().read(n)
        if chunk:
            with _lock:
                _counter["bytes"] += len(chunk)
        return chunk


def install():
    speedtest.HTTPDownloader = LiveDownloader
    speedtest.HTTPUploaderData = LiveUploaderData
