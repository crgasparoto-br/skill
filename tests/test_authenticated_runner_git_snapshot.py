import base64
import copy
import hashlib
import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "entregar-issue" / "scripts"))
AuthenticatedRunnerGitSnapshot = importlib.import_module(
    "authenticated_runner_git_snapshot"
).AuthenticatedRunnerGitSnapshot

class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self.repo = 'fixture/tooling'
        self.base, self.head, self.tree = ('a'*40, 'b'*40, 'c'*40)
        self.path = '.github/test-policy.json'
        self.raw = b'{"fixture":true}\n'
        self.blob = hashlib.sha1(b'blob '+str(len(self.raw)).encode()+b'\0'+self.raw).hexdigest()
        self.commit = {"sha": self.base, "tree": {"sha": self.tree}}
        self.rows = [{"path": ".github", "type": "tree", "mode": "040000", "sha": "d" * 40},
                     {"path": self.path, "type": "blob", "mode": "100644", "sha": self.blob, "size": len(self.raw)}]
        self.record = {"sha": self.tree, "truncated": False, "tree": self.rows}
        self.file = {"sha": self.blob, "size": len(self.raw), "encoding": "base64",
                     "content": base64.b64encode(self.raw).decode()}
        self.calls=[]
    def api(self, path):
        self.calls.append(path)
        base='/repos/'+self.repo+'/git'
        labels={base+'/commits/'+self.base:self.commit, base+'/trees/'+self.tree+'?recursive=1':self.record,
                base+'/blobs/'+self.blob:self.file}
        return copy.deepcopy(labels[path])
    def snapshot(self):
        return AuthenticatedRunnerGitSnapshot(self.api,self.repo,self.base,self.head)
    def test_blob_bytes_and_regular_source_share_cached_tree(self):
        s=self.snapshot()
        s.require_regular(self.base,self.path)
        self.assertEqual(s.read_regular(self.base,self.path),self.raw)
        self.assertEqual(len(self.calls),3)
    def test_unpinned_subject(self):
        with self.assertRaises(ValueError):
            self.snapshot().require_regular('e'*40,self.path)
        self.assertFalse(self.calls)
    def test_absence_not_truncation(self):
        del self.rows[-1]
        self.assertIsNone(self.snapshot().read_regular(self.base,self.path))
        self.record['truncated']=True
        with self.assertRaises(ValueError):
            self.snapshot().read_regular(self.base,self.path)
    def test_symlink_is_not_missing_or_regular(self):
        self.rows[-1]['mode']='120000'
        with self.assertRaises(ValueError):
            self.snapshot().read_regular(self.base,self.path)
    def test_submodule_ancestor(self):
        self.rows[0].update(mode='160000',type='commit')
        with self.assertRaises(ValueError):
            self.snapshot().require_regular(self.base,self.path)
    def test_duplicate_tree_rows(self):
        self.rows.append(copy.deepcopy(self.rows[-1]))
        with self.assertRaises(ValueError):
            self.snapshot().require_regular(self.base,self.path)
    def test_inexact_tree_object(self):
        self.record['sha']='d'*40
        with self.assertRaises(ValueError):
            self.snapshot().require_regular(self.base,self.path)
    def test_blob_digest_mismatch_even_when_same_size(self):
        self.file['content']=base64.b64encode(b'X'+self.raw[1:]).decode()
        with self.assertRaises(ValueError):
            self.snapshot().read_regular(self.base,self.path)
    def test_unsafe_lexical_path(self):
        with self.assertRaises(ValueError):
            self.snapshot().require_regular(self.base,'../test.py')
        self.assertFalse(self.calls)
if __name__=='__main__':
    unittest.main()
