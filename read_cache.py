"""Bounded single-flight cache for public, read-only reference data."""
from collections import OrderedDict
from copy import deepcopy
import threading
import time

class ReadCache:
    def __init__(self, ttl=60, limit=64):
        self.ttl,self.limit=ttl,limit
        self.values=OrderedDict();self.pending={};self.lock=threading.RLock()
    def get(self,key,load):
        while True:
            with self.lock:
                saved=self.values.get(key)
                if saved and saved[0]>time.monotonic():
                    self.values.move_to_end(key)
                    return deepcopy(saved[1])
                event=self.pending.get(key)
                owner=event is None
                if owner:event=self.pending[key]=threading.Event()
            if owner:break
            if not event.wait(45):raise RuntimeError('Reference data request timed out')
        try:
            value=load()
            with self.lock:
                self.values[key]=(time.monotonic()+self.ttl,deepcopy(value))
                self.values.move_to_end(key)
                while len(self.values)>self.limit:self.values.popitem(last=False)
            return value
        finally:
            with self.lock:
                self.pending.pop(key,None);event.set()
