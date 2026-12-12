"""Bounded, retryable comment initialization/sweep outside collector admission.

Jobs and comment versions stay in existing SQL. Missed sync hints are recovered
by a keyset sweep of the verified archive index, including after process restart.
"""
from contextlib import contextmanager
from threading import Event
import time
from collections import OrderedDict
from startup import Startup,error_type,known_code


class CommentMaintenance:
    def __init__(self,db,feed,emit,guard,clock=time.monotonic):
        self.db,self.feed,self.emit,self.guard,self.clock=db,feed,emit,guard,clock
        self.feed_only=Event()
        self.comments=None;self.cursor=None;self.generation=0;self.sweeping_generation=-1
        self.complete=False;self.failures=0;self.retry_at=0;self.status='pending';self.hints=OrderedDict();self.next_public_poll=0
    def dirty(self,ids=()):
        changed=False
        for sid in ids:
            changed=True
            if len(self.hints)>=1024:break  # overflow is recovered by the archive sweep
            self.hints[sid]=None
        if changed:self.rescan()
    def rescan(self):self.generation+=1;self.complete=False
    def step(self,sources):
        if self.clock()<self.retry_at:return
        try:
            self.guard()
            if self.comments is None:
                with Startup(self.emit).phase('comments_initialization'),self.db.transaction():
                    from comments_store import Comments
                    comments=Comments(self.db)
                self.comments=comments
            hints=list(self.hints)[:128]
            if hints:
                with Startup(self.emit).phase('comments_synchronization'):
                    deferred=self.comments.sync([row for sid in hints if (row:=self.feed.index.get(sid))],sources)
                for sid in hints:
                    if sid not in deferred:self.hints.pop(sid,None)
            if not self.complete:
                if self.cursor is None:self.sweeping_generation=self.generation
                with Startup(self.emit).phase('comments_synchronization'):
                    rows=list(self.feed.index.after(self.cursor,128))
                    deferred=set()
                    if rows:
                        deferred=self.comments.sync([row for _,row in rows],sources)
                        if not deferred:self.cursor=rows[-1][0]
                    if not deferred and len(rows)<128:
                        self.cursor=None;self.complete=self.sweeping_generation==self.generation
                self.emit('comments_sync_progress',rows=len(rows),sweep_complete=self.complete)
            self.failures=0;self.retry_at=0;self.status='ok' if self.complete else 'partial'
        except Exception as error:
            self.guard()  # A lost database session must stop the entire writer.
            self.failures+=1;self.retry_at=self.clock()+min(300,2**min(self.failures,8))
            self.status='degraded'
            self.emit('comments_maintenance_failed',error_code=known_code(error) or 'comments_maintenance_failed',
                      error_type=error_type(error),retry_seconds=min(300,2**min(self.failures,8)))
    @contextmanager
    def feed_work(self):
        """Only the single writer can open this window, after comment publication."""
        self.feed_only.set()
        try:
            yield
        finally:
            self.feed_only.clear()

    def poll_public(self,can_poll,*,maintenance_active,stopping):
        # Supervisor calls while holding its SQL lock. Never race the comments
        # Drive maintenance task or start a second child. This path never writes Drive.
        if stopping or self.comments is None or self.status=='degraded':
            return
        if maintenance_active and not self.feed_only.is_set():
            return
        now=self.clock()
        if now<self.next_public_poll:return
        self.next_public_poll=now+15
        try:
            self.guard()
            if can_poll():self.comments.tick(self.emit,public_only=True)
        except Exception as error:
            self.guard()
            self.emit('comments_public_poll_failed',error_type=error_type(error))

    def close(self):
        if self.comments is not None:self.comments.close()
