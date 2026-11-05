"""Release temporary archive allocations before launching the next browser."""
import ctypes
import gc
from pathlib import Path
import sys


def resident_bytes():
    try:
        for line in Path('/proc/self/status').read_text().splitlines():
            if line.startswith('VmRSS:'):
                return int(line.split()[1])*1024
    except OSError:
        pass
    return None


def release():
    before=resident_bytes()
    gc.collect()
    if sys.platform.startswith('linux'):
        try:
            trim=ctypes.CDLL(None).malloc_trim
            trim.argtypes=[ctypes.c_size_t]
            trim.restype=ctypes.c_int
            trim(0)
        except (AttributeError,OSError):
            pass
    return {'rss_before':before,'rss_after':resident_bytes()}


if __name__=='__main__':
    # Image-build regression: discarded archive-sized buffers must not remain
    # resident when the same process is about to admit a Chromium subprocess.
    buffers=[bytearray(64*1024) for _ in range(1024)]
    peak=resident_bytes()
    del buffers
    result=release()
    if peak is not None and result['rss_after'] is not None:
        assert peak-result['rss_after']>32*1024**2, 'temporary_memory_not_released'
    print('Temporary memory release verified')
