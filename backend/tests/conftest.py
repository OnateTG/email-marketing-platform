"""Unit-test-only Redis/RQ doubles so pure backend tests run without infrastructure.
Integration/deployment checks must still use the real redis and rq packages/services.
"""
import sys, types
if "redis" not in sys.modules:
    redis_mod = types.ModuleType("redis")
    class Redis:
        @classmethod
        def from_url(cls, *args, **kwargs): return cls()
        def ping(self): return True
        def lock(self, *args, **kwargs):
            class Lock:
                def acquire(self, blocking=True): return True
                def release(self): return None
            return Lock()
    redis_mod.Redis = Redis
    sys.modules["redis"] = redis_mod
if "rq" not in sys.modules:
    rq_mod = types.ModuleType("rq")
    class Queue:
        def __init__(self, *args, **kwargs): pass
        def enqueue(self, *args, **kwargs): return None
        def enqueue_in(self, *args, **kwargs): return None
        def enqueue_at(self, *args, **kwargs): return None
    class Retry:
        def __init__(self, *args, **kwargs): pass
    class Worker:
        @classmethod
        def all(cls, connection=None): return []
    rq_mod.Queue, rq_mod.Retry, rq_mod.Worker = Queue, Retry, Worker
    sys.modules["rq"] = rq_mod
