import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from rea_tree_compare import classify, compare  # noqa: E402


class TreeTests(unittest.TestCase):
    def test_candidate_change(self):
        self.assertEqual(classify('a','a','b'),'CANDIDATE_CHANGE_REVIEW')
    def test_divergent(self):
        self.assertEqual(classify('a','b','c'),'DIVERGENT_REVIEW')
    def test_already_integrated(self):
        self.assertEqual(classify('a','b','b'),'ALREADY_MAIN')
    def test_delete_never_auto(self):
        self.assertEqual(classify('a','a',None),'CANDIDATE_DELETE_HOLD')
    def test_main_change(self):
        self.assertEqual(classify('a','b','a'),'MAIN_ONLY_CHANGE')
    def test_add_conflict(self):
        self.assertEqual(classify(None,'a','b'),'DIVERGENT_REVIEW')
    def test_actual_git_three_way(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            def run(*args):
                return subprocess.check_output(['git', '-C', str(repo), '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', *args], text=True).strip()
            run('init', '-q')
            (repo / 'a.py').write_text('x=1')
            run('add', 'a.py')
            run('commit', '-qm', 'base')
            base = run('rev-parse', 'HEAD')
            (repo / 'a.py').write_text('x=2')
            run('commit', '-qam', 'main')
            main = run('rev-parse', 'HEAD')
            run('checkout', '-q', '--detach', base)
            (repo / 'a.py').write_text('x=3')
            run('commit', '-qam', 'candidate')
            candidate = run('rev-parse', 'HEAD')
            result = compare(repo, main, candidate)
            self.assertEqual(result['base'], base)
            self.assertEqual(result['rows'][0]['status'], 'DIVERGENT_REVIEW')
            self.assertEqual(result['qualification'], 'HOLD')


if __name__ == '__main__':
    unittest.main()
