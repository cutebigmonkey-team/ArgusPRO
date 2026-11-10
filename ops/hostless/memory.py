"""Release temporary archive allocations before launching the next browser."""
import ctypes
import gc
from pathlib import Path
import sys
import resource


def measurement():
    """Payload-free process and container readings, including child memory."""
    result={'rss_bytes':resident_bytes(),
            'process_peak_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*(1 if sys.platform=='darwin' else 1024)}
    for field,filename in [('container_bytes','memory.current'),
                           ('container_peak_bytes','memory.peak'),('container_limit_bytes','memory.max')]:
        try:
            value=(Path('/sys/fs/cgroup')/filename).read_text().strip()
            result[field]=int(value) if value!='max' else None
        except (OSError,ValueError):result[field]=None
    return result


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
