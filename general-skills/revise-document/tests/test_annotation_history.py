"""Synthetic checkpoint lifecycle; no human document or editor session is touched."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

class AnnotationHistoryTests(unittest.TestCase):
    def test_capture_reply_decision_survive_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            def git(*args):
                return subprocess.check_output(["git", "-C", directory, *args], env=env, text=True).strip()
            git("init", "-q")
            git("config", "user.name", "Fixture Writer")
            git("config", "user.email", "fixture@example.invalid")
            def checkpoint(text, message):
                (root / "draft.md").write_text(text)
                git("add", "draft.md")
                git("-c", "commit.gpgsign=false", "commit", "-qm", message)
                return git("rev-parse", "HEAD")
            baseline = 'The workshop was costly.\n'
            anchor = '{==costly==}'
            comment = '{author="Writer" date="2026-12-03" source="chat annotation">>Replace costly with affordable.<<}'
            annotated = baseline.replace('costly', anchor + comment)
            capture = checkpoint(annotated, 'Capture synthetic annotation')
            reply = '{author="Reviewer">>I will make that requested replacement.<<}'
            discussion = checkpoint(annotated.replace(comment, comment + reply), 'Record synthetic response')
            checkpoint('The workshop was affordable.\n', 'Apply requested edit and clear visible thread')
            self.assertEqual(git('show', capture + ':draft.md'), annotated.strip())
            self.assertEqual(git('show', discussion + ':draft.md'), annotated.replace(comment, comment + reply).strip())
            self.assertEqual((root / 'draft.md').read_text(), 'The workshop was affordable.\n')
            self.assertNotIn('{>>', (root / 'draft.md').read_text())

if __name__ == '__main__':
    unittest.main()
