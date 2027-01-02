import errno
import tempfile
import time

SURE_SN = 10


class Klasor(tempfile.TemporaryDirectory):
    def cleanup(self):
        son = time.monotonic() + SURE_SN
        while True:
            try:
                return super().cleanup()
            except OSError as e:
                if e.errno != errno.ENOTEMPTY or time.monotonic() > son:
                    raise
                time.sleep(0.05)
