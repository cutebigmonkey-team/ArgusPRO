"""Small offline fixtures for the existing ephemeral storage quota."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import ANY,Mock,patch
import zipfile

import archive_index
from continuous import Child,DeferredPackage
from drive_store import EncodedSizeLimit,encoded,encoded_file
import run as collector
import schedule_store
import worker


class ScratchProfileTests(unittest.TestCase):
    def package(self,size):
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,'w',compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr('posts.jsonl',b'x'*size)
        return stream.getvalue()

    def test_serializer_preserves_wire_bytes_and_never_writes_past_cap(self):
        value={'items':[{'text':'Справжній текст 🚒'}],'packages':[]}
        expected=encoded(value);stream=io.BytesIO()
        sha,size=encoded_file(value,stream,max_bytes=len(expected))
        self.assertEqual((stream.getvalue(),sha,size),
            (expected,hashlib.sha256(expected).hexdigest(),len(expected)))
        stream=io.BytesIO()
        with self.assertRaises(EncodedSizeLimit) as caught:
            encoded_file(value,stream,max_bytes=12)
        self.assertLessEqual(stream.tell(),12)
        self.assertEqual(caught.exception.written,stream.tell())
        self.assertGreater(caught.exception.minimum_size,12)

    def test_pending_expansion_refused_before_disk_or_ack_and_retained(self):
        blob=self.package(65)
        pending=object.__new__(worker.Pending)
        pending.journal=Mock();pending.db=Mock()
        row={'package':blob,'digest':hashlib.sha256(blob).hexdigest(),'report':'{}'}
        pending.db.execute.return_value.fetchone.return_value=row
        with patch.dict(os.environ,{archive_index.PROFILE_ENV:'hostless-2g'}), \
                patch.object(archive_index,'PROFILE_PACKAGE_BYTES',64), patch('worker.memory_phase'), \
                patch('worker.tempfile.TemporaryDirectory',side_effect=AssertionError('must not create scratch')):
            with self.assertRaises(DeferredPackage):pending.prepare()
            self.assertEqual(pending.db.execute.call_count,1)
            self.assertEqual(pending.db.execute.call_args[0][0],
                'SELECT * FROM runtime_pending WHERE slot=1')
            with self.assertRaises(DeferredPackage):
                pending.publish(Mock(),{'blob':blob,'report':{}})
        self.assertEqual(row['package'],blob)

    def test_package_capacity_is_opt_in_and_compressed_bound_precedes_parse(self):
        with patch.dict(os.environ,{},clear=True):
            worker.check_scratch_package(b'legacy package bytes still use the existing validator')
        with patch.dict(os.environ,{archive_index.PROFILE_ENV:'hostless-2g'}), \
                patch.object(archive_index,'PROFILE_PACKAGE_BYTES',64):
            worker.check_scratch_package(self.package(64))
            with patch.object(worker,'MAX_BATCH_BYTES',2), \
                    patch('zipfile.ZipFile',side_effect=AssertionError('must reject bytes before ZIP parse')):
                with self.assertRaises(DeferredPackage):worker.check_scratch_package(b'xxx')

    def test_drive_pending_refused_before_disk_and_durable_record_retained(self):
        blob=self.package(65);store=Mock()
        staged={'state':'pending','package':base64.b64encode(blob).decode(),
            'sha256':hashlib.sha256(blob).hexdigest(),'report':{}}
        store.read_json.return_value=staged
        with patch.dict(os.environ,{archive_index.PROFILE_ENV:'hostless-2g'}), \
                patch.object(archive_index,'PROFILE_PACKAGE_BYTES',64), \
                patch('worker.tempfile.TemporaryDirectory',side_effect=AssertionError('must not write recovery ZIP')):
            with self.assertRaises(DeferredPackage):worker.recover_drive(store,Mock(),Mock())
        store.json.assert_not_called()
        self.assertEqual(staged['state'],'pending')
        self.assertEqual(base64.b64decode(staged['package']),blob)

    def test_stream_result_prefix_keeps_existing_oversize_quarantine(self):
        self.assertEqual(collector.MAX_STREAM_RESULT_BYTES,schedule_store.MAX_RESULT)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict(os.environ,{'ARGUS_COLLECTOR_RUNTIME':'hostless'}), \
                patch.object(collector,'MAX_STREAM_RESULT_BYTES',64), \
                patch('continuous.MAX_RESULT',64):
            root=Path(tmp);spool=root/'result/spool';spool.mkdir(parents=True)
            path=spool/'fixture.json';normal={'text':'Текст 🚒'}
            collector.write_stream_result(path,normal)
            self.assertEqual(path.read_bytes(),json.dumps(normal,ensure_ascii=False).encode())
            collector.write_stream_result(path,{'text':'x'*200})
            self.assertEqual(path.stat().st_size,65)
            child=object.__new__(Child);source={'id':'fixture','platform':'rss'}
            child.root=root;child.owners={'fixture':source};child.emit=Mock()
            child.proc=SimpleNamespace(poll=lambda:0)
            schedule=Mock()
            self.assertTrue(child.poll(schedule))
            schedule.quarantine.assert_called_once_with(source,'source_result_too_large',ANY)
            schedule.stage.assert_not_called()
            self.assertFalse(path.exists())


if __name__=='__main__':unittest.main()
