"""Release temporary archive allocations before launching the next browser.

Hostless Free is ~768 MiB. Admission is memory-aware: light HTTP/RSS lanes use a
smaller reserve than Chromium browser lanes, and critical pressure refuses new
collectors while delivery continues.
"""
import ctypes
import gc
from pathlib import Path
import sys
import resource

# Hostless Free container budget. Keep below the hard cgroup max so a Chromium
# spike cannot OOM-kill the supervisor mid-delivery.
DEFAULT_BUDGET_BYTES = 768 * 1024 ** 2
LIGHT_RESERVE_BYTES = 96 * 1024 ** 2
BROWSER_RESERVE_BYTES = 240 * 1024 ** 2
CRITICAL_HEADROOM_BYTES = 48 * 1024 ** 2
WARN_RATIO = 0.78
CRITICAL_RATIO = 0.90


def cold_file_bytes():
    """Conservative cgroup-v2 estimate for deciding whether to advise a disk file."""
    try:
        stats=dict(line.split() for line in Path('/sys/fs/cgroup/memory.stat').read_text().splitlines())
        cached=min(int(stats['inactive_file']),int(stats['file'])-int(stats['shmem']))
        return max(0,cached-int(stats['file_dirty'])-int(stats['file_writeback']))
    except (OSError,KeyError,ValueError):
        return None


def measurement():
    """Payload-free process and container readings, including child memory."""
    result = {
        'rss_bytes': resident_bytes(),
        'process_peak_bytes': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == 'darwin' else 1024),
    }
    import os
    statuses = {}
    pending = [os.getpid()]
    visited = set()
    while pending:
        pid = pending.pop()
        if pid in visited:
            continue
        visited.add(pid)
        path = Path('/proc') / str(pid) / 'status'
        try:
            fields = {line.split(':', 1)[0]: line.split(':', 1)[1].strip()
                      for line in path.read_text().splitlines() if ':' in line}
            statuses[pid] = int(fields.get('VmRSS', '0 kB').split()[0]) * 1024
            for children in (path.parent / 'task').glob('*/children'):
                try:
                    pending.extend(int(value) for value in children.read_text().split())
                except OSError:
                    continue
        except (OSError, ValueError, KeyError):
            continue
    result['process_tree_bytes'] = sum(statuses.values()) or None
    result['child_processes'] = max(0, len(statuses) - 1)
    result['children_rss_bytes'] = {
        str(pid): rss for pid, rss in statuses.items() if pid != os.getpid()
    }
    for field, filename in (
        ('container_bytes', 'memory.current'),
        ('container_peak_bytes', 'memory.peak'),
        ('container_limit_bytes', 'memory.max'),
    ):
        try:
            value = (Path('/sys/fs/cgroup') / filename).read_text().strip()
            result[field] = int(value) if value != 'max' else None
        except (OSError, ValueError):
            result[field] = None
    return result


def process_rss_bytes(pid):
    try:
        for line in (Path('/proc') / str(pid) / 'status').read_text().splitlines():
            if line.startswith('VmRSS:'):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        return None
    return None


def headroom(*, budget_bytes=DEFAULT_BUDGET_BYTES):
    measured = measurement()
    limit = measured.get('container_limit_bytes')
    ceiling = min(budget_bytes, limit) if limit is not None else budget_bytes
    used = measured.get('container_bytes') if limit is not None else measured.get('process_tree_bytes')
    if used is None or ceiling is None:
        return None, measured
    return max(0, ceiling - used), measured


def pressure_level(*, budget_bytes=DEFAULT_BUDGET_BYTES):
    """ok | warn | critical | unknown — based on container/process occupancy."""
    free, measured = headroom(budget_bytes=budget_bytes)
    if free is None:
        return 'unknown', measured
    limit = measured.get('container_limit_bytes')
    ceiling = min(budget_bytes, limit) if limit is not None else budget_bytes
    used = ceiling - free
    ratio = used / ceiling if ceiling else 1.0
    if free <= CRITICAL_HEADROOM_BYTES or ratio >= CRITICAL_RATIO:
        return 'critical', measured
    if ratio >= WARN_RATIO or free <= BROWSER_RESERVE_BYTES:
        return 'warn', measured
    return 'ok', measured


def can_admit(*, kind='any', budget_bytes=DEFAULT_BUDGET_BYTES, reserve_bytes=None):
    """Admit a new collector only when headroom covers the lane reserve.

    kind:
      light   — telegram/rss/youtube HTTP readers (and embed-first social)
      browser — facebook/vk/ok/threads Chromium lanes
      any     — conservative default (browser-sized reserve)

    Critical pressure still blocks Chromium. One light reader may continue when
    free RAM still covers LIGHT_RESERVE so Instagram/TikTok/X are not fully
    starved while delivery reclaims memory.
    """
    if kind == 'light':
        reserve = LIGHT_RESERVE_BYTES if reserve_bytes is None else reserve_bytes
    elif kind == 'browser':
        reserve = BROWSER_RESERVE_BYTES if reserve_bytes is None else reserve_bytes
    else:
        reserve = BROWSER_RESERVE_BYTES if reserve_bytes is None else reserve_bytes
    level, measured = pressure_level(budget_bytes=budget_bytes)
    if level == 'critical' and kind != 'light':
        return False
    if level == 'warn' and kind == 'browser':
        return False
    limit = measured.get('container_limit_bytes')
    ceiling = min(budget_bytes, limit) if limit is not None else budget_bytes
    used = measured.get('container_bytes') if limit is not None else measured.get('process_tree_bytes')
    free = None if used is None or ceiling is None else max(0, ceiling - used)
    if level == 'critical' and kind == 'light':
        # Soft critical: keep a single HTTP/embed lane alive without Chromium.
        return free is not None and free > LIGHT_RESERVE_BYTES
    # Missing measurements never masquerade as zero memory use.
    return used is not None and used + reserve < ceiling


def resident_bytes():
    try:
        for line in Path('/proc/self/status').read_text().splitlines():
            if line.startswith('VmRSS:'):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


def release():
    before = resident_bytes()
    gc.collect()
    if sys.platform.startswith('linux'):
        try:
            trim = ctypes.CDLL(None).malloc_trim
            trim.argtypes = [ctypes.c_size_t]
            trim.restype = ctypes.c_int
            trim(0)
        except (AttributeError, OSError):
            pass
    return {'rss_before': before, 'rss_after': resident_bytes()}


if __name__ == '__main__':
    # Image-build regression: discarded archive-sized buffers must not remain
    # resident when the same process is about to admit a Chromium subprocess.
    buffers = [bytearray(64 * 1024) for _ in range(1024)]
    peak = resident_bytes()
    del buffers
    result = release()
    if peak is not None and result['rss_after'] is not None:
        assert peak - result['rss_after'] > 32 * 1024 ** 2, 'temporary_memory_not_released'
    print('Temporary memory release verified')
