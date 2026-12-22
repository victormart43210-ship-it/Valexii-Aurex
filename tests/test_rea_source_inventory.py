import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import rea_capability_router as router  # noqa: E402


def test_inventory_does_not_execute_source(tmp_path):
    source = tmp_path / 'sample.py'
    source.write_text('raise RuntimeError("never execute")\nimport os\nclass Example:\n    def method(self): pass\n')
    result = router.inventory(source)
    assert result['imports'] == ['os']
    assert result['classes'] == ['Example']
    assert result['functions'] == ['method']
    assert result['authority'] == 'NONE'
    assert result['qualification'] == 'HOLD'


def test_inventory_rejects_large_source(tmp_path):
    source = tmp_path / 'large.py'
    source.write_bytes(b' ' * (262144 + 1))
    with pytest.raises(ValueError, match='size'):
        router.inventory(source)


def test_inventory_rejects_symlink(tmp_path):
    source = tmp_path / 'sample.py'
    source.write_text('pass')
    link = tmp_path / 'link.py'
    link.symlink_to(source)
    with pytest.raises(ValueError, match='regular'):
        router.inventory(link)
