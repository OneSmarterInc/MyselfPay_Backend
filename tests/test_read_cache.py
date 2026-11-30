import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from read_cache import ReadCache

class ReadCacheTests(unittest.TestCase):
    def test_single_flight_and_isolation(self):
        cache=ReadCache();calls=[]
        def load():calls.append(1);return {'hospitals':[{'name':'Original'}]}
        with ThreadPoolExecutor(max_workers=8) as workers:values=list(workers.map(lambda _:cache.get('same',load),range(16)))
        self.assertEqual(len(calls),1);values[0]['hospitals'][0]['name']='Changed'
        self.assertEqual(cache.get('same',load)['hospitals'][0]['name'],'Original')
        cache.get('different',load);self.assertEqual(len(calls),2)
    def test_expiry_errors_and_bound(self):
        cache=ReadCache(ttl=60,limit=2)
        with self.assertRaises(ValueError):cache.get('failure',lambda:(_ for _ in ()).throw(ValueError('retry')))
        self.assertEqual(cache.get('failure',lambda:1),1)
        cache.get('second',lambda:2);cache.get('third',lambda:3);self.assertEqual(len(cache.values),2)
        with patch('read_cache.time.monotonic',return_value=float('inf')):
            self.assertEqual(cache.get('third',lambda:4),4)
