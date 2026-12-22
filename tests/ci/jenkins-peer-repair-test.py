#!/usr/bin/env python3
"""Execute repaired trust boundaries using only synthetic files and services."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts/jenkins'))
import control


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.base=Path(self.temp.name)
        original=control.private_file
        self.install(control,'private_file',lambda path,owner=0:original(path,owner=os.getuid()))
    def install(self,obj,name,value):
        item=patch.object(obj,name,value);item.start();self.addCleanup(item.stop);return item


class ControlTests(Fixture):
    def test_bounded_job_report_rejects_fifo_links_owner_size_and_types(self):
        path=self.base/'report'
        os.mkfifo(path)
        started=time.monotonic()
        with self.assertRaises(control.Refused):control.read_job_report(path,os.getuid())
        self.assertLess(time.monotonic()-started,.5);path.unlink()
        target=self.base/'target';target.write_text('{}');path.symlink_to(target)
        with self.assertRaises(control.Refused):control.read_job_report(path,os.getuid())
        path.unlink();path.write_text('x'*65537)
        with self.assertRaises(control.Refused):control.read_job_report(path,os.getuid())
        path.write_text('{"phase":')
        self.assertIsNone(control.read_job_report(path,os.getuid()))
        path.write_text('[]')
        with self.assertRaises(control.Refused):control.read_job_report(path,os.getuid())
        path.write_text('{"phase":"starting"}')
        with self.assertRaises(control.Refused):control.read_job_report(path,os.getuid()+1)
        self.assertEqual(control.read_job_report(path,os.getuid()),{'phase':'starting'})


if __name__=='__main__':unittest.main()
